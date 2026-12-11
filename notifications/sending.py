"""The one place a notification actually leaves the building.

Kept separate from the task and the queue so a request can use it directly when no worker is
reachable, and so the next channel only has to add a branch here. Email now
goes through the multi-provider dispatcher (which persists the attempt
history and settles quota); the Notification row remains the retry schedule
the sweeps read.
"""

import logging

from .dispatcher import EmailDeliveryError, deliver, ensure_delivery_for_notification
from .models import Notification

logger = logging.getLogger(__name__)

__all__ = ["EmailDeliveryError", "send_notification", "send_email"]


def send_notification(notification):
    if notification.channel == Notification.EMAIL:
        return send_email(notification)
    raise ValueError(f"Nothing can deliver the {notification.get_channel_display()} channel yet.")


def send_email(notification):
    """Submit one Notification through the dispatcher.

    Returns True when a provider accepted the message. Raises
    ``EmailDeliveryError`` (carrying the failure category) otherwise, so the
    caller's existing retry bookkeeping on the Notification row still
    applies — permanent failures are marked as such there too.
    """
    delivery = ensure_delivery_for_notification(notification)
    # The Notification claim (tasks.claim) already gated on its own
    # next_attempt_at lease, so the delivery schedule must not gate again.
    outcome = deliver(delivery, ignore_schedule=True)
    if outcome.accepted:
        logger.info("Email to %s accepted by %s.", notification.recipient, outcome.provider_kind or "provider")
        return True
    raise EmailDeliveryError(
        outcome.error_message or f"Email delivery not accepted ({outcome.status}).",
        category=outcome.category,
        delivery_uuid=outcome.delivery_uuid,
    )
