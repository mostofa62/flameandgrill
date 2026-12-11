"""Turns a message into a row the queue can work through, then tells a worker about it."""

import logging

from django.conf import settings
from django.db import transaction
from django.template.loader import render_to_string
from django_q.tasks import async_task

from foods.models import SiteSetting

from .models import EmailDelivery, Notification
from .sending import send_notification
from .tasks import DELIVER_TASK

logger = logging.getLogger(__name__)


def email_context(order, order_url="", claim_url=""):
    site = SiteSetting.get_solo()
    return {
        "order": order,
        "site_name": site.site_name,
        "currency": site.currency_symbol,
        "opening_hours": site.opening_hours,
        "order_url": order_url or order.get_absolute_url(),
        "claim_url": claim_url,
    }


def record_order_confirmation(order, order_url="", claim_url=""):
    """Write the message down before anything tries to send it.

    Rendering happens here, at the moment the order is placed, so a send that only succeeds
    two hours later still tells the customer what they were told then. Returns None when
    there is no address to write to.

    The business-event key makes a second call for the same order return the
    first message instead of emailing the customer twice.
    """
    recipient = order.email or (order.user.email if order.user_id else "")
    if not recipient:
        logger.info("Order %s has no email address on it; nothing to record.", order.reference)
        return None
    context = email_context(order, order_url, claim_url)
    # A subject has to stay on one line, and the site name it is built from is typed into the
    # admin, so newlines are folded out rather than trusted away.
    subject = "".join(render_to_string("notifications/order_confirmation_subject.txt", context).splitlines()).strip()
    body = render_to_string("notifications/order_confirmation.txt", context)
    return record_message(
        recipient,
        subject,
        body,
        order=order,
        category=EmailDelivery.ORDER_CONFIRMATION,
        business_event_key=f"order_confirmation:{order.pk}",
        user=order.user if order.user_id else None,
    )


def record_message(
    recipient,
    subject,
    body,
    order=None,
    category=EmailDelivery.GENERAL,
    html_body="",
    business_event_key="",
    user=None,
):
    """One ledger row per message, whatever asked for it.

    Creates the linked ``EmailDelivery`` in the same transaction: the
    Notification is the retry schedule the sweeps read, the delivery is the
    provider-level trace (strategy, quota, attempts, provider message id).
    When ``business_event_key`` names an event already recorded, the existing
    notification is returned — a checkout retried in the browser must not
    produce a second confirmation email.
    """
    if business_event_key:
        existing = EmailDelivery.objects.filter(business_event_key=business_event_key).first()
        if existing is not None:
            if existing.notification_id:
                return existing.notification
            # A delivery exists without a Notification (direct mail API); record nothing new.
            return None
    with transaction.atomic():
        notification = Notification.objects.create(
            channel=Notification.EMAIL,
            order=order,
            recipient=recipient,
            subject=subject,
            body=body,
            max_attempts=settings.NOTIFICATION_MAX_ATTEMPTS,
        )
        EmailDelivery.objects.create(
            category=category,
            recipient=recipient,
            recipients=[recipient] if recipient else [],
            from_email=settings.DEFAULT_FROM_EMAIL,
            subject=subject,
            text_body=body,
            html_body=html_body or "",
            notification=notification,
            order=order,
            user=user,
            business_event_key=business_event_key,
            max_attempts=settings.NOTIFICATION_MAX_ATTEMPTS,
        )
    return notification


def hand_over(notification, label):
    try:
        async_task(DELIVER_TASK, notification.pk)
    except Exception:
        # Losing the order over a stopped task queue would be the worse failure, so the page
        # that queued the message pays for one synchronous send instead. The row is written
        # either way, so the scheduled sweep finishes the job later if this attempt fails too.
        logger.exception("Could not enqueue %s; sending it from this request.", label)
        notification.mark_attempted()
        try:
            send_notification(notification)
            notification.mark_sent()
        except Exception as exc:
            notification.record_failure(exc, permanent=getattr(exc, "permanent", False))


def queue_order_confirmation(order, order_url="", claim_url=""):
    """Record the row and hand it to a worker once it is really in the database.

    Waiting for the commit matters: a worker that starts a moment too early would try to send
    an order a rollback is about to erase, and the row would vanish with it.
    """

    def enqueue():
        notification = record_order_confirmation(order, order_url, claim_url)
        if notification is not None:
            hand_over(notification, f"order {order.reference}")

    transaction.on_commit(enqueue)


def queue_password_reset(recipient, subject, body, html_body=""):
    """Record a reset link and hand it to a worker, so it reads like any other message.

    Django would have posted it from the request instead, which leaves no row behind and keeps
    the mail out of the application log. The token in the body stays usable until the password
    actually changes, so a retry hours later still delivers a link that works.
    """
    notification = record_message(
        recipient, subject, body, category=EmailDelivery.PASSWORD_RESET, html_body=html_body
    )
    transaction.on_commit(lambda: hand_over(notification, f"password reset for {recipient}"))
    return notification


def queue_welcome_email(user):
    """Registration welcome mail: recorded like every other message, deduped per user.

    Queued (not sent inline) so a mail failure can never roll back or break
    a registration that has already succeeded.
    """
    recipient = getattr(user, "email", "") or ""
    if not recipient:
        return None
    context = {
        "site_name": SiteSetting.get_solo().site_name,
        "user": user,
        "name": user.get_short_name() if hasattr(user, "get_short_name") else recipient,
    }
    subject = "".join(render_to_string("notifications/welcome_subject.txt", context).splitlines()).strip()
    body = render_to_string("notifications/welcome.txt", context)
    notification = record_message(
        recipient,
        subject,
        body,
        category=EmailDelivery.WELCOME,
        business_event_key=f"welcome:{user.pk}",
        user=user,
    )
    if notification is not None:
        transaction.on_commit(lambda: hand_over(notification, f"welcome email for {recipient}"))
    return notification


def queue_otp_code(recipient, code, expires_minutes, name=""):
    """Send the change-password code the same way: a row first, then a worker that reads it.

    Worth knowing where the digits go: they sit in this row's body until the send succeeds, the
    same as a reset link does. Console email mode is what makes them readable while debugging.
    """
    context = {
        "site_name": SiteSetting.get_solo().site_name,
        "recipient": recipient,
        "name": name,
        "code": code,
        "expires_minutes": expires_minutes,
    }
    subject = "".join(
        render_to_string("notifications/otp_code_subject.txt", context).splitlines()
    ).strip()
    body = render_to_string("notifications/otp_code.txt", context)
    notification = record_message(recipient, subject, body, category=EmailDelivery.PASSWORD_CHANGE_CODE)
    transaction.on_commit(lambda: hand_over(notification, f"password code for {recipient}"))
    return notification
