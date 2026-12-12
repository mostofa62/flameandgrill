"""The worker side of the outbox: send one row, and sweep for rows that are due again.

Every run — sweep or single delivery — writes an ``EmailTaskLog`` row and
application-log lines saying what it found and what happened to each item,
so "the scheduler succeeded" is never the whole story.
"""

import logging
import time

from django.db import transaction
from django.utils import timezone
from django_q.tasks import async_task

from .dispatcher import deliver as deliver_outbox_delivery
from .email_providers.base import sanitize_error
from .models import EmailDelivery, EmailTaskLog, Notification
from .sending import send_notification
from .task_logs import finish_log, record_log, start_log

logger = logging.getLogger(__name__)

# How many rows a sweep may hand over, so an outage that leaves a pile of overdue mail does not
# turn the first sweep back into a burst.
MAX_PER_SWEEP = 50

DELIVER_TASK = "notifications.tasks.deliver_notification"
DELIVER_EMAIL_TASK = "notifications.tasks.deliver_email_delivery"


def _notification_detail(notification, result, outcome_status="", provider_kind="", error=""):
    delivery = getattr(notification, "email_delivery", None)
    return {
        "notification_id": notification.pk,
        "recipient": notification.recipient,
        "result": result,
        "delivery_uuid": str(delivery.delivery_uuid) if delivery else "",
        "delivery_status": outcome_status or (delivery.status if delivery else ""),
        "provider": provider_kind or (delivery.provider.kind if delivery and delivery.provider_id else ""),
        "attempts": f"{notification.attempts}/{notification.max_attempts}",
        "error": sanitize_error(error) if error else "",
    }


def deliver_notification(pk):
    """Send one row once. The row carries the retry plan, and the scheduled sweep brings the
    second chance."""
    started = time.monotonic()
    notification = claim(pk)
    if notification is None:
        record_log(
            "Deliver notification", DELIVER_TASK, status=EmailTaskLog.SKIPPED,
            skipped=1, details=[{"notification_id": pk, "result": "skipped_not_due"}],
        )
        logger.info("Notification %s skipped: not due, already sent, or already being worked on.", pk)
        return False
    try:
        send_notification(notification)
    except Exception as exc:
        category = getattr(exc, "category", "") or type(exc).__name__
        permanent = getattr(exc, "permanent", False)
        notification.record_failure(exc, permanent=permanent)
        duration_ms = int((time.monotonic() - started) * 1000)
        record_log(
            "Deliver notification", DELIVER_TASK, status=EmailTaskLog.FAILED,
            due=1, failed=1,
            details=[_notification_detail(notification, "failed", provider_kind="", error=f"{category}: {exc}")],
            error=str(exc),
        )
        logger.warning(
            "Notification %s (delivery %s) failed on attempt %s of %s [%s] after %sms: %s",
            pk,
            getattr(getattr(notification, "email_delivery", None), "delivery_uuid", ""),
            notification.attempts,
            notification.max_attempts,
            category,
            duration_ms,
            sanitize_error(str(exc)),
        )
        return False
    notification.mark_sent()
    duration_ms = int((time.monotonic() - started) * 1000)
    detail = _notification_detail(notification, "accepted", outcome_status=EmailDelivery.ACCEPTED)
    record_log(
        "Deliver notification", DELIVER_TASK, status=EmailTaskLog.SUCCESS,
        due=1, accepted=1, details=[detail],
    )
    logger.info(
        "Notification %s sent to %s via %s (delivery %s) after %sms.",
        pk, notification.recipient, detail["provider"] or "provider",
        detail["delivery_uuid"], duration_ms,
    )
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
    changing how long a failed send waits before it is tried again. The run
    (due count, enqueued ids, enqueue failures) lands in EmailTaskLog and
    the application log; per-message outcomes are logged by
    ``deliver_notification`` when a worker picks each row up.
    """
    started = time.monotonic()
    log = start_log("Notification retry sweep", "notifications.tasks.dispatch_due_notifications")
    due = list(
        Notification.objects.filter(
            status=Notification.PENDING,
            next_attempt_at__lte=timezone.now(),
        )
        .order_by("next_attempt_at")
        .values_list("pk", flat=True)[:MAX_PER_SWEEP]
    )
    details = []
    enqueued = 0
    enqueue_failures = 0
    first_error = ""
    for pk in due:
        try:
            async_task(DELIVER_TASK, pk)
            enqueued += 1
            details.append({"notification_id": pk, "result": "enqueued"})
        except Exception as exc:
            enqueue_failures += 1
            first_error = first_error or str(exc)
            details.append({"notification_id": pk, "result": "enqueue_failed", "error": sanitize_error(str(exc))})
            logger.warning("Sweep could not enqueue notification %s: %s", pk, sanitize_error(str(exc)))
    finish_log(
        log, due=len(due), enqueued=enqueued,
        failed=enqueue_failures, skipped=0 if due else 0,
        details=details, error=first_error,
    )
    duration_ms = int((time.monotonic() - started) * 1000)
    if due:
        logger.info(
            "Notification sweep (log %s): %s due, %s enqueued, %s enqueue failure(s) in %sms.",
            getattr(log, "pk", ""), len(due), enqueued, enqueue_failures, duration_ms,
        )
    else:
        logger.info("Notification sweep (log %s): nothing due in %sms.", getattr(log, "pk", ""), duration_ms)
    return len(due)


def deliver_email_delivery(pk):
    """Send one unlinked EmailDelivery (direct ``django.core.mail`` mail) once.

    The dispatcher claims the row itself, so this stays a thin worker entry
    point; the outcome is recorded on the delivery, its attempts, and here.
    """
    started = time.monotonic()
    delivery = EmailDelivery.objects.filter(pk=pk).first()
    if delivery is None:
        record_log(
            "Deliver email delivery", DELIVER_EMAIL_TASK, status=EmailTaskLog.SKIPPED,
            skipped=1, details=[{"delivery_id": pk, "result": "skipped_missing"}],
        )
        return False
    outcome = deliver_outbox_delivery(delivery, ignore_schedule=True)
    duration_ms = int((time.monotonic() - started) * 1000)
    detail = {
        "delivery_id": delivery.pk,
        "delivery_uuid": outcome.delivery_uuid,
        "recipient": delivery.recipient,
        "result": outcome.status,
        "provider": outcome.provider_kind,
        "category": outcome.category,
        "error": sanitize_error(outcome.error_message),
    }
    counts = {"accepted": 0, "failed": 0, "deferred": 0, "unknown": 0}
    if outcome.accepted:
        counts["accepted"] = 1
    elif outcome.status == EmailDelivery.UNKNOWN:
        counts["unknown"] = 1
    elif outcome.status == EmailDelivery.DEFERRED:
        counts["deferred"] = 1
    else:
        counts["failed"] = 1
    record_log(
        "Deliver email delivery", DELIVER_EMAIL_TASK,
        status=EmailTaskLog.SUCCESS if outcome.accepted else EmailTaskLog.FAILED,
        due=1, details=[detail], error=outcome.error_message, **counts,
    )
    logger.info(
        "Email delivery %s -> %s via %s [%s] after %sms%s",
        outcome.delivery_uuid, outcome.status, outcome.provider_kind or "?",
        outcome.category, duration_ms,
        f": {sanitize_error(outcome.error_message)}" if outcome.error_message else "",
    )
    return outcome.accepted


def dispatch_due_deliveries():
    """Sweep for deliveries with no Notification row (direct mail-API sends).

    Linked deliveries are swept through their Notification instead, so the
    two schedules can never double-send the same message. Unknown outcomes
    are deliberately not swept: they need a human (or a webhook) to reconcile.
    """
    started = time.monotonic()
    log = start_log("Email delivery retry sweep", "notifications.tasks.dispatch_due_deliveries")
    due = list(
        EmailDelivery.objects.filter(
            notification__isnull=True,
            status__in=[EmailDelivery.PENDING, EmailDelivery.RETRYING, EmailDelivery.DEFERRED],
            next_attempt_at__lte=timezone.now(),
        )
        .order_by("next_attempt_at")
        .values_list("pk", flat=True)[:MAX_PER_SWEEP]
    )
    details = []
    enqueued = 0
    enqueue_failures = 0
    first_error = ""
    for pk in due:
        try:
            async_task(DELIVER_EMAIL_TASK, pk)
            enqueued += 1
            details.append({"delivery_id": pk, "result": "enqueued"})
        except Exception as exc:
            enqueue_failures += 1
            first_error = first_error or str(exc)
            details.append({"delivery_id": pk, "result": "enqueue_failed", "error": sanitize_error(str(exc))})
            logger.warning("Delivery sweep could not enqueue delivery %s: %s", pk, sanitize_error(str(exc)))
    finish_log(log, due=len(due), enqueued=enqueued, failed=enqueue_failures, details=details, error=first_error)
    duration_ms = int((time.monotonic() - started) * 1000)
    logger.info(
        "Email delivery sweep (log %s): %s due, %s enqueued, %s enqueue failure(s) in %sms.",
        getattr(log, "pk", ""), len(due), enqueued, enqueue_failures, duration_ms,
    )
    return len(due)
