import base64
import logging

from django.conf import settings
from django.core.mail import get_connection
from django.core.mail.backends.base import BaseEmailBackend

from .dispatcher import EmailDeliveryError, deliver
from .models import EmailDelivery, EmailSetting

logger = logging.getLogger(__name__)

CONSOLE_BACKEND = "django.core.mail.backends.console.EmailBackend"
SMTP_BACKEND = "django.core.mail.backends.smtp.EmailBackend"

# Internal routing headers (consumed here, never sent to providers).
CATEGORY_HEADER = "X-FG-Email-Category"
BUSINESS_KEY_HEADER = "X-FG-Business-Key"


class SiteEmailBackend(BaseEmailBackend):
    """Sends through the multi-provider dispatcher when providers are configured.

    Being the project's ``EMAIL_BACKEND`` means Django's own messages - the
    password reset one - follow the same providers, quotas, attempt history
    and delivery tracking as queued mail, instead of quietly going somewhere
    else. When no ``ProviderConfig`` rows exist at all, the dispatcher falls
    back to the legacy Email Settings transport (console or SMTP), exactly
    as before. Every message is persisted as an ``EmailDelivery`` before it
    is submitted, so direct ``send_mail`` calls are traceable too.

    Compatibility: ``send_mail``, ``send_mass_mail``, ``EmailMessage`` and
    ``EmailMultiAlternatives`` (HTML alternative, CC/BCC, Reply-To,
    attachments, custom headers) all flow through here. With
    ``fail_silently=False`` a non-accepted delivery raises
    ``EmailDeliveryError`` after the attempt has been recorded, matching
    Django's SMTP behaviour of surfacing failures to the caller.
    """

    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self._setting = None

    def open(self):
        self._setting = EmailSetting.get_solo()
        return True

    def close(self):
        self._setting = None

    def send_messages(self, email_messages):
        if self._setting is None:
            self.open()
        sent = 0
        for message in email_messages:
            delivery = self._record(message)
            outcome = deliver(delivery)
            if outcome.accepted:
                sent += 1
            elif not self.fail_silently:
                raise EmailDeliveryError(
                    outcome.error_message or f"Email not accepted ({outcome.status}).",
                    category=outcome.category,
                    delivery_uuid=outcome.delivery_uuid,
                )
            elif not outcome.accepted:
                logger.warning(
                    "Email delivery %s not accepted (%s): %s",
                    outcome.delivery_uuid, outcome.category, outcome.error_message,
                )
        return sent

    def _record(self, message):
        setting = self._setting or EmailSetting.get_solo()
        configured = setting.from_address
        from_email = message.from_email
        if configured and from_email in (None, "", settings.DEFAULT_FROM_EMAIL):
            # The address in the admin is the one customers should see, so it replaces the
            # project default on messages built without an explicit sender.
            from_email = configured
            message.from_email = configured

        headers = dict(getattr(message, "extra_headers", {}) or {})
        category = headers.pop(CATEGORY_HEADER, EmailDelivery.GENERAL) or EmailDelivery.GENERAL
        business_key = headers.pop(BUSINESS_KEY_HEADER, "") or ""
        if business_key:
            existing = EmailDelivery.objects.filter(business_event_key=business_key).first()
            if existing is not None:
                return existing

        html_body = ""
        for content, content_type in getattr(message, "alternatives", []) or []:
            if content_type == "text/html":
                html_body = content
                break

        attachments = []
        for att in getattr(message, "attachments", []) or []:
            filename, content, mimetype = _attachment_parts(att)
            if isinstance(content, str):
                content = content.encode("utf-8")
            attachments.append(
                {
                    "name": filename or "attachment",
                    "mimetype": mimetype or "application/octet-stream",
                    "content_b64": base64.b64encode(content or b"").decode("ascii"),
                }
            )

        recipients = list(getattr(message, "to", []) or [])
        return EmailDelivery.objects.create(
            category=category if category in dict(EmailDelivery.CATEGORY_CHOICES) else EmailDelivery.OTHER,
            recipient=recipients[0] if recipients else "",
            recipients=recipients,
            cc_recipients=list(getattr(message, "cc", []) or []),
            bcc_recipients=list(getattr(message, "bcc", []) or []),
            reply_to_recipients=list(getattr(message, "reply_to", []) or []),
            from_email=from_email or "",
            subject=message.subject or "",
            text_body=message.body or "",
            html_body=html_body,
            headers=headers,
            attachments=attachments,
            business_event_key=business_key,
            max_attempts=getattr(settings, "NOTIFICATION_MAX_ATTEMPTS", 5),
        )


def _attachment_parts(att):
    if isinstance(att, (list, tuple)):
        filename = att[0] if len(att) > 0 else ""
        content = att[1] if len(att) > 1 else b""
        mimetype = att[2] if len(att) > 2 else ""
        return filename, content, mimetype
    # EmailAttachment / MIMEBase-like objects.
    return (
        getattr(att, "filename", None) or getattr(att, "name", None) or "",
        att.get_payload(decode=True) if hasattr(att, "get_payload") else getattr(att, "content", b""),
        getattr(att, "mimetype", None) or getattr(att, "Content-Type", "") or "",
    )


def build_backend(setting, fail_silently=False):
    """Legacy transport picker, kept for callers/tests that used it directly.

    Picks the real transport for this send: an SMTP server, or the log.
    The dispatcher does not use this (it would recurse); provider adapters
    build their own explicit connections.
    """
    if setting.is_smtp_ready:
        return get_connection(
            backend=SMTP_BACKEND,
            host=setting.host,
            port=setting.port or getattr(settings, "EMAIL_PORT", 587),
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
