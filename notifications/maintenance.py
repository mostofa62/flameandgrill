"""Housekeeping for Django-Q's own task log.

Django-Q writes one row per finished task into its ``django_q_task`` table, which is what the
*Successful tasks* and *Failed tasks* pages in the admin read. Those rows are useful while
somebody is looking at the queue, but they are not the site's real ledger — that is
``notifications.Notification``. Keeping them forever only grows the database.

Django-Q's ``save_limit`` trims successful rows by *count* (250 by default) and never touches
failed rows, and nothing is time based. This module adds the missing half: a bulk delete by age.
One scheduled task does the whole sweep — rows are never deleted one queued task at a time — and
the deletes run in small batches so a first-run backlog cannot take a long lock (or much memory)
on a small free-tier database.

A Django-Q schedule created by migration ``0004_schedule_task_cleanup`` runs this periodically
(hourly by default, starting at the next full hour). Both knobs are configurable:

* how often it runs — ``Q_TASK_CLEANUP_INTERVAL_HOURS`` when the schedule is first seeded, then
  the schedule row itself under *Admin → Scheduled tasks* (for example, daily at a quiet hour);
* how long rows are kept — ``Q_TASK_SUCCESS_RETENTION_HOURS`` and
  ``Q_TASK_FAILURE_RETENTION_HOURS`` in the environment.

The retention test is a rolling window evaluated at run time: each run deletes rows whose
``stopped`` (finish time) is older than ``now - retention``. So with a 4-hour-success window, a
run at 19:00 removes successes finished before 15:00, and the 20:00 run removes the 15:00–16:00
batch — the window slides forward by exactly one interval per run. Runs missed while the free
service is asleep are not replayed (``Q_CLUSTER_CATCH_UP`` is false): on wake the scheduler
enqueues a single cleanup, whose cutoff is computed then, so nothing that aged out in the
meantime survives either.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from django_q.models import Task

logger = logging.getLogger(__name__)

# Rows deleted per DELETE statement. Keeps each statement (and its lock) short on the free-tier
# PostgreSQL and bounds memory by the batch, not by the size of the backlog.
DELETE_BATCH_SIZE = 1000

# Fallbacks matching flame_grill/settings.py, for settings objects that predate these names.
DEFAULT_SUCCESS_RETENTION_HOURS = 24
DEFAULT_FAILURE_RETENTION_HOURS = 168


def _hours(value):
    """Turn a setting or command-line value into a usable, non-negative number of hours."""
    return max(int(value), 0)


def _delete_in_batches(rows, batch_size):
    """Delete everything in ``rows`` (a queryset), ``batch_size`` rows per DELETE.

    Each batch is its own short statement, so the table stays writable between batches and a
    huge first-run backlog is cleared progressively instead of in one long lock. Returns the
    total number of rows removed.
    """
    total = 0
    while True:
        ids = list(rows.order_by("pk").values_list("pk", flat=True)[:batch_size])
        if not ids:
            return total
        total += rows.model.objects.filter(pk__in=ids).delete()[0]
        if len(ids) < batch_size:
            return total


def purge_finished_tasks(success_hours=None, failure_hours=None, dry_run=False, batch_size=DELETE_BATCH_SIZE):
    """Delete finished Django-Q tasks older than the configured windows.

    Successful and failed tasks can be kept for different lengths of time, because a failure
    is usually worth reading for longer than a success. ``stopped`` is the moment the task
    finished, so the cutoff means "finished before this instant".

    Returns a dict with the number of successful and failed rows removed (or, with
    ``dry_run``, the number that *would* be removed). Negative values are treated as zero,
    which clears every finished row of that kind.
    """
    success_hours = _hours(
        getattr(settings, "Q_TASK_SUCCESS_RETENTION_HOURS", DEFAULT_SUCCESS_RETENTION_HOURS)
        if success_hours is None
        else success_hours
    )
    failure_hours = _hours(
        getattr(settings, "Q_TASK_FAILURE_RETENTION_HOURS", DEFAULT_FAILURE_RETENTION_HOURS)
        if failure_hours is None
        else failure_hours
    )
    batch_size = max(int(batch_size), 1)

    now = timezone.now()
    success_rows = Task.objects.filter(
        success=True,
        stopped__lt=now - timedelta(hours=success_hours),
    )
    failure_rows = Task.objects.filter(
        success=False,
        stopped__lt=now - timedelta(hours=failure_hours),
    )

    if dry_run:
        successes = success_rows.count()
        failures = failure_rows.count()
    else:
        successes = _delete_in_batches(success_rows, batch_size)
        failures = _delete_in_batches(failure_rows, batch_size)

    if successes or failures:
        logger.info(
            "%s %s successful and %s failed Django-Q task record(s).",
            "Would remove" if dry_run else "Removed",
            successes,
            failures,
        )
    else:
        logger.debug("Django-Q task log is already inside its retention windows.")

    # Record the run where a human can find it (Admin -> Email task logs),
    # not only in the application log. Never let logging break the cleanup.
    try:
        from .task_logs import record_log

        record_log(
            "Django-Q task log cleanup",
            "notifications.maintenance.purge_finished_tasks",
            due=successes + failures,
            failed=failures if not dry_run else 0,
            details=[{
                "result": "dry_run" if dry_run else "purged",
                "success_deleted": successes,
                "failure_deleted": failures,
                "success_hours": success_hours,
                "failure_hours": failure_hours,
            }],
        )
    except Exception:
        logger.warning("Could not write cleanup task log.", exc_info=True)

    return {"success": successes, "failure": failures, "dry_run": dry_run}
