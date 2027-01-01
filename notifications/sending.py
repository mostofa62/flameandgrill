"""The one place a message actually leaves the building.

Sends directly through the project's EMAIL_BACKEND (Gmail API, SMTP, or console), chosen
by the Email Settings admin row. No queue, worker, or notification table involved.
"""

import logging

from django.core.mail import EmailMessage

logger = logging.getLogger(__name__)


def send_email(subject, body, recipient):
    """Send one email now. Raises on failure so the caller can decide what to do."""
    EmailMessage(subject, body, None, [recipient]).send()
    logger.info("Email to %s sent.", recipient)
    return True
