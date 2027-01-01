"""Builds and sends site emails directly, with no queue or notification table.

Rendering happens at the moment of the action, so the customer gets exactly what was
shown on the site. Sending is scheduled after the current transaction commits so a
rolled-back order never produces an email.
"""

import logging

from urllib.parse import urlsplit

from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse

from foods.models import SiteSetting

from .sending import send_email

logger = logging.getLogger(__name__)


def email_context(order, order_url="", claim_url=""):
    site = SiteSetting.get_solo()
    resolved_order_url = order_url or order.get_absolute_url()
    parts = urlsplit(resolved_order_url)
    origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
    return {
        "order": order,
        "site_name": site.site_name,
        "currency": site.currency_symbol,
        "opening_hours": site.opening_hours,
        "order_url": resolved_order_url,
        "claim_url": claim_url,
        "account_email": order.email or (order.user.email if order.user_id else ""),
        "login_url": f"{origin}{reverse('accounts:login')}",
    }


def _render_order_confirmation(order, order_url="", claim_url=""):
    """Return (recipient, subject, body), or None when there is no address to write to."""
    recipient = order.email or (order.user.email if order.user_id else "")
    if not recipient:
        logger.info("Order %s has no email address on it; nothing to send.", order.reference)
        return None
    context = email_context(order, order_url, claim_url)
    # A subject has to stay on one line, and the site name it is built from is typed into the
    # admin, so newlines are folded out rather than trusted away.
    subject = "".join(render_to_string("notifications/order_confirmation_subject.txt", context).splitlines()).strip()
    body = render_to_string("notifications/order_confirmation.txt", context)
    return recipient, subject, body


def _send_safely(subject, body, recipient, label):
    try:
        return send_email(subject, body, recipient)
    except Exception:
        # A failed email must not undo the order or sign-up that triggered it; the error
        # is logged with the email backend's details so the admin can fix the settings.
        logger.exception("Could not send %s to %s.", label, recipient)
        return False


def send_order_confirmation(order, order_url="", claim_url=""):
    """Send the order confirmation (plus account/registration details) after commit."""
    rendered = _render_order_confirmation(order, order_url, claim_url)
    if rendered is None:
        return False
    recipient, subject, body = rendered
    transaction.on_commit(
        lambda: _send_safely(subject, body, recipient, f"order confirmation for {order.reference}")
    )
    return True


def send_password_reset(recipient, subject, body):
    """Send a password reset link directly."""
    return send_email(subject, body, recipient)


def send_otp_code(recipient, code, expires_minutes, name=""):
    """Send the change-password code email; returns False if delivery failed."""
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
    return _send_safely(subject, body, recipient, f"password code for {recipient}")
