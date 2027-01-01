"""The project's EMAIL_BACKEND: picks Console, Gmail API, or SMTP per the admin setting.

Render blocks outbound SMTP ports, so the Gmail API (HTTPS/443) is the transport for hosted
deployments. A VPS or paid plan can switch the admin to SMTP without any code change.
"""

import base64
import json
import logging
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.mail import get_connection
from django.core.mail.backends.base import BaseEmailBackend

from .models import EmailSetting

logger = logging.getLogger(__name__)

CONSOLE_BACKEND = "django.core.mail.backends.console.EmailBackend"
SMTP_BACKEND = "django.core.mail.backends.smtp.EmailBackend"

TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


class GmailAPIError(RuntimeError):
    """The Google OAuth or Gmail API call failed."""


class GmailAPIEmailBackend(BaseEmailBackend):
    """Sends Django EmailMessage objects through the Gmail API using an OAuth refresh token."""

    def __init__(self, setting, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.setting = setting
        self._access_token = None

    def open(self):
        return True

    def close(self):
        self._access_token = None

    def access_token(self):
        """Exchange the refresh token for a short-lived access token (cached per backend)."""
        if self._access_token:
            return self._access_token
        data = urlencode(
            {
                "client_id": self.setting.effective_client_id,
                "client_secret": self.setting.effective_client_secret,
                "refresh_token": self.setting.effective_refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode("utf-8")
        request = Request(
            TOKEN_URL,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=settings.EMAIL_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, OSError, ValueError) as exc:
            raise GmailAPIError(f"Google OAuth token exchange failed: {exc}") from exc
        token = payload.get("access_token")
        if not token:
            raise GmailAPIError(f"Google OAuth response had no access_token: {payload}")
        self._access_token = token
        return token

    def _send_one(self, message):
        # Django's MIME mixin emits LF; Gmail's raw message expects RFC 822 CRLF.
        raw_bytes = message.message().as_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        encoded = base64.urlsafe_b64encode(raw_bytes).decode("ascii").rstrip("=")
        body = json.dumps({"raw": encoded}).encode("utf-8")
        request = Request(
            GMAIL_SEND_URL,
            data=body,
            headers={
                "Authorization": f"Bearer {self.access_token()}",
                "Content-Type": "application/json; charset=utf-8",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=settings.EMAIL_TIMEOUT) as response:
                result = json.loads(response.read().decode("utf-8"))
        except (HTTPError, OSError, ValueError) as exc:
            raise GmailAPIError(f"Gmail API send failed for {message.to}: {exc}") from exc
        logger.info("Gmail API sent message id=%s to %s", result.get("id"), message.to)

    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            try:
                self._send_one(message)
                sent += 1
            except Exception as exc:
                logger.exception("Could not send email to %s via Gmail API.", message.to)
                if not self.fail_silently:
                    raise GmailAPIError(str(exc)) from exc
        return sent


class SiteEmailBackend(BaseEmailBackend):
    """Dispatches to the transport chosen in the Email Settings admin row."""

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
    """Pick the real transport: Gmail API, SMTP, or the log."""
    if setting.is_gmail_ready:
        return GmailAPIEmailBackend(setting, fail_silently=fail_silently)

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

    if setting.uses_gmail_api:
        logger.warning(
            "Email Settings are set to Gmail API but the sender or Google OAuth credentials "
            "are missing; writing to console instead."
        )
    elif setting.uses_smtp:
        logger.warning(
            "Email Settings are set to SMTP but host, from address or password is missing; "
            "writing to console instead."
        )
    return get_connection(
        backend=CONSOLE_BACKEND,
        from_email=setting.from_address or None,
        fail_silently=True,
    )
