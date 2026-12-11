"""Observability for the queue and the mail providers.

A queue row is not proof a worker is running, so this module reports what
was actually observed: when a task last *finished* (the last time the
sweep/cleanup demonstrably ran), how much mail is waiting, and when the
schedules are next due. On Render Free the service (and qcluster with it)
sleeps when idle; a stale "last execution" here is the honest signal, and
pending deliveries stay visible in the admin until the service wakes.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

SWEEP_FUNCTION = "notifications.tasks.dispatch_due_notifications"
CLEANUP_FUNCTION = "notifications.maintenance.purge_finished_tasks"


def _last_task_finished(func_name):
    try:
        from django_q.models import Schedule, Task
    except Exception:  # pragma: no cover - django_q always installed here
        return None, None
    task = (
        Task.objects.filter(func=func_name, stopped__isnull=False)
        .order_by("-stopped")
        .first()
    )
    schedule = Schedule.objects.filter(func=func_name).order_by("next_run").first()
    return (task.stopped if task else None), (schedule.next_run if schedule else None)


def q_cluster_health():
    from django_q.models import Task

    from .models import EmailDelivery, Notification

    now = timezone.now()
    sweep_last, sweep_next = _last_task_finished(SWEEP_FUNCTION)
    cleanup_last, _cleanup_next = _last_task_finished(CLEANUP_FUNCTION)
    last_any = Task.objects.filter(stopped__isnull=False).order_by("-stopped").first()
    return {
        "sync_mode": bool(getattr(settings, "Q_CLUSTER", {}).get("sync", False)),
        "workers_configured": getattr(settings, "Q_CLUSTER", {}).get("workers"),
        "last_task_finished_at": last_any.stopped if last_any else None,
        "last_sweep_finished_at": sweep_last,
        "next_sweep_at": sweep_next,
        "last_cleanup_finished_at": cleanup_last,
        "pending_notifications": Notification.objects.filter(status=Notification.PENDING).count(),
        "pending_deliveries": EmailDelivery.objects.filter(
            status__in=[EmailDelivery.PENDING, EmailDelivery.RETRYING, EmailDelivery.DEFERRED, EmailDelivery.PROCESSING]
        ).count(),
        "unknown_deliveries": EmailDelivery.objects.filter(status=EmailDelivery.UNKNOWN).count(),
        "failed_tasks_24h": Task.objects.filter(success=False, stopped__gte=now - timedelta(hours=24)).count(),
        "successful_tasks_24h": Task.objects.filter(success=True, stopped__gte=now - timedelta(hours=24)).count(),
        # A task finishing recently means a worker ran recently; it is NOT a
        # live heartbeat and goes stale the moment the free service sleeps.
        "worker_recently_observed": bool(
            last_any and last_any.stopped and (now - last_any.stopped) < timedelta(minutes=5)
        ),
    }
