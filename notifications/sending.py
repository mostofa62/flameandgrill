"""The one place a notification actually leaves the building.

Kept separate from the task and the queue so a request can use it directly when no worker is
reachable, and so the next channel only has to add a branch here.
"""

import logging

from django.core.mail import EmailMessage

from .models import Notification

logger = logging.getLogger(__name__)


def send_notification(notification):
    if notification.channel == Notification.EMAIL:
        return send_email(notification)
    raise ValueError(f"Nothing can deliver the {notification.get_channel_display()} channel yet.")


def send_email(notification):
    """A bare send - the caller owns the row and decides what a failure means."""
    EmailMessage(notification.subject, notification.body, None, [notification.recipient]).send()
    logger.info("Email to %s sent.", notification.recipient)
    return True
