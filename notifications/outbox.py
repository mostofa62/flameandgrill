"""Turns a message into a Notification row and sends it."""

import logging

from django.conf import settings
from django.db import transaction
from django.template.loader import render_to_string

from foods.models import SiteSetting

from .models import Notification
from .sending import send_notification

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
    return record_message(recipient, subject, body, order=order)


def record_message(recipient, subject, body, order=None):
    """One ledger row per message, whatever asked for it."""
    return Notification.objects.create(
        channel=Notification.EMAIL,
        order=order,
        recipient=recipient,
        subject=subject,
        body=body,
        max_attempts=settings.NOTIFICATION_MAX_ATTEMPTS,
    )


def hand_over(notification, label):
    """Record the message without sending it (notifications disabled in this deployment)."""
    logger.info("Notification recorded but not sent (%s): %s", label, notification.recipient)
    return notification


def queue_order_confirmation(order, order_url="", claim_url=""):
    """Record the confirmation message after commit (sending disabled)."""

    def record_it():
        notification = record_order_confirmation(order, order_url, claim_url)
        if notification is not None:
            hand_over(notification, f"order {order.reference}")

    transaction.on_commit(record_it)


def queue_password_reset(recipient, subject, body):
    """Record a password reset message after commit (sending disabled)."""
    notification = record_message(recipient, subject, body)
    transaction.on_commit(lambda: hand_over(notification, f"password reset for {recipient}"))
    return notification


def queue_otp_code(recipient, code, expires_minutes, name=""):
    """Record a password-change code message after commit (sending disabled)."""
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
    notification = record_message(recipient, subject, body)
    transaction.on_commit(lambda: hand_over(notification, f"password code for {recipient}"))
    return notification
