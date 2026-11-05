import logging

from django.conf import settings
from django.core.mail import get_connection
from django.core.mail.backends.base import BaseEmailBackend

from .models import EmailSetting

logger = logging.getLogger(__name__)

CONSOLE_BACKEND = "django.core.mail.backends.console.EmailBackend"
SMTP_BACKEND = "django.core.mail.backends.smtp.EmailBackend"


class SiteEmailBackend(BaseEmailBackend):
    """Sends through whatever the Email Settings row says at the moment the mail leaves.

    Being the project's ``EMAIL_BACKEND`` means Django's own messages - the password reset
    one - follow the admin switch too, instead of quietly going somewhere else.
    """

    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self._setting = None
        self._delegate = None

    def open(self):
        self._setting = EmailSetting.get_solo()
        self._delegate = build_backend(self._setting, self.fail_silently)
        return self._delegate.open()

    def close(self):
        delegate, self._delegate = self._delegate, None
        if delegate is None:
            return None
        return delegate.close()

    def send_messages(self, email_messages):
        if self._delegate is None:
            self.open()
        configured = self._setting.from_address
        if configured:
            # The address in the admin is the one customers should see, so it replaces the
            # project default on messages built without an explicit sender.
            for message in email_messages:
                if message.from_email in (None, "", settings.DEFAULT_FROM_EMAIL):
                    message.from_email = configured
        return self._delegate.send_messages(email_messages)


def build_backend(setting, fail_silently=False):
    """Picks the real transport for this send: an SMTP server, or the log."""
    if setting.is_smtp_ready:
        return get_connection(
            backend=SMTP_BACKEND,
            host=setting.host,
            port=setting.port or settings.EMAIL_PORT,
            username=setting.username or None,
            password=setting.password,
            use_tls=setting.use_tls,
            use_ssl=setting.use_ssl,
            timeout=settings.EMAIL_TIMEOUT,
            from_email=setting.from_address or None,
            fail_silently=fail_silently,
        )
    if setting.uses_smtp:
        logger.warning(
            "Email Settings are set to %s but host, from address or password is missing; "
            "writing to console instead.",
            EmailSetting.SMTP,
        )
    return get_connection(
        backend=CONSOLE_BACKEND,
        from_email=setting.from_address or None,
        fail_silently=True,
    )
