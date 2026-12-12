"""Readable run logs for mail tasks and sweeps.

Django-Q's task table answers "did it throw?" — these rows answer "what did
it actually do?": how much was due, what was enqueued, and the outcome of
each notification/delivery (ids, provider, status, error category). Details
are sanitized by the callers and never contain bodies, tokens or secrets.
Logging itself must never break a send, so every helper swallows its own
failures (and says so in the application log).
"""

import logging

from django.utils import timezone

from .email_providers.base import sanitize_error
from .models import EmailTaskLog

logger = logging.getLogger(__name__)

MAX_DETAILS = 200


def _safe(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:
        logger.warning("Could not write email task log.", exc_info=True)
        return None


def start_log(task_label, func=""):
    def _create():
        return EmailTaskLog.objects.create(
            task_label=task_label,
            func=func,
            status=EmailTaskLog.SUCCESS,
            started_at=timezone.now(),
            details=[],
        )

    return _safe(_create)


def finish_log(log, status=None, due=0, enqueued=0, accepted=0, failed=0, deferred=0,
               unknown=0, skipped=0, details=None, error=""):
    if log is None:
        return None

    def _finish():
        finished = timezone.now()
        if status is None:
            if failed and not (accepted or enqueued):
                derived = EmailTaskLog.FAILED
            elif failed:
                derived = EmailTaskLog.PARTIAL
            elif due == 0 and enqueued == 0 and accepted == 0:
                derived = EmailTaskLog.SKIPPED
            else:
                derived = EmailTaskLog.SUCCESS
        else:
            derived = status
        log.status = derived
        log.finished_at = finished
        log.duration_ms = int((finished - log.started_at).total_seconds() * 1000) if log.started_at else None
        log.due_count = due
        log.enqueued_count = enqueued
        log.accepted_count = accepted
        log.failed_count = failed
        log.deferred_count = deferred
        log.unknown_count = unknown
        log.skipped_count = skipped
        log.details = list(details or [])[:MAX_DETAILS]
        log.error = sanitize_error(error)
        log.save(update_fields=[
            "status", "finished_at", "duration_ms", "due_count", "enqueued_count",
            "accepted_count", "failed_count", "deferred_count", "unknown_count",
            "skipped_count", "details", "error",
        ])
        return log

    return _safe(_finish)


def record_log(task_label, func="", status=None, due=0, enqueued=0, accepted=0, failed=0,
               deferred=0, unknown=0, skipped=0, details=None, error=""):
    """One-shot log for a single-item task (start + finish in one call)."""
    log = start_log(task_label, func)
    if log is None:
        return None
    return finish_log(
        log, status=status, due=due, enqueued=enqueued, accepted=accepted, failed=failed,
        deferred=deferred, unknown=unknown, skipped=skipped, details=details, error=error,
    )


def add_detail(log, detail):
    if log is None:
        return
    details = list(log.details or [])
    details.append(detail)
    log.details = details[:MAX_DETAILS]
