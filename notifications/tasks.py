"""The worker side of the outbox: send one row, and sweep for rows that are due again."""

import logging

from django.db import transaction
from django.utils import timezone
from django_q.tasks import async_task

from .models import Notification
from .sending import send_notification

logger = logging.getLogger(__name__)

# How many rows a sweep may hand over, so an outage that leaves a pile of overdue mail does not
# turn the first sweep back into a burst.
MAX_PER_SWEEP = 50

DELIVER_TASK = "notifications.tasks.deliver_notification"


def deliver_notification(pk):
    """Send one row once. The row carries the retry plan, and the scheduled sweep brings the
    second chance."""
    notification = claim(pk)
    if notification is None:
        return False
    try:
        send_notification(notification)
    except Exception as exc:
        notification.record_failure(exc)
        logger.warning(
            "Notification %s failed on attempt %s of %s: %s",
            pk,
            notification.attempts,
            notification.max_attempts,
            exc,
        )
        return False
    notification.mark_sent()
    return True


def claim(pk):
    """Take the row for this worker: count the attempt and move its deadline into the future.

    Locking the row and pushing ``next_attempt_at`` forward in one transaction is what stops a
    second worker, or a sweep arriving again mid-send, from sending the same email twice.
    """
    with transaction.atomic():
        notification = (
            Notification.objects.select_for_update()
            .filter(pk=pk, status=Notification.PENDING, next_attempt_at__lte=timezone.now())
            .first()
        )
        if notification is None:
            logger.info("Notification %s is not due, already sent, or already being worked on.", pk)
            return None
        notification.mark_attempted()
        return notification


def dispatch_due_notifications():
    """The scheduled sweep: every row whose wait has run out goes back to a worker.

    The waiting itself lives on the row, so the schedule can run as often as it likes without
    changing how long a failed send waits before it is tried again.
    """
    due = list(
        Notification.objects.filter(
            status=Notification.PENDING,
            next_attempt_at__lte=timezone.now(),
        )
        .order_by("next_attempt_at")
        .values_list("pk", flat=True)[:MAX_PER_SWEEP]
    )
    for pk in due:
        async_task(DELIVER_TASK, pk)
    if due:
        logger.info("Sweep handed %s due notification(s) to the workers.", len(due))
    return len(due)
