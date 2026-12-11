"""SMTP and console providers: the pre-existing behaviour, behind the same interface.

Both go through Django's explicit backends (never the project's
``SiteEmailBackend``, which would recurse into the dispatcher). SMTP on
Render Free is blocked on ports 25/465/587 — connection timeouts there are
classified ``uncertain`` by the dispatcher only for HTTP providers; here a
timeout during connect is a *connect* failure before any submission, so it
classifies as temporary (see ``classify_error`` use in ``send``).
"""

import smtplib

from django.core.mail import EmailMessage, EmailMultiAlternatives, get_connection

from .base import (
    ACCEPTED,
    PERMANENT_MESSAGE,
    PERMANENT_PROVIDER,
    TEMPORARY,
    BaseEmailProvider,
    ProviderResult,
    sanitize_error,
)

CONSOLE_BACKEND = "django.core.mail.backends.console.EmailBackend"
SMTP_BACKEND = "django.core.mail.backends.smtp.EmailBackend"


def _build_message(message, sender_name, sender_email, connection):
    from_value = f"{sender_name} <{sender_email}>" if sender_name else sender_email
    if message.html:
        email = EmailMultiAlternatives(
            subject=message.subject or "",
            body=message.text or "",
            from_email=from_value,
            to=list(message.to or []),
            cc=list(message.cc or []),
            bcc=list(message.bcc or []),
            reply_to=list(message.reply_to or []),
            headers=dict(message.headers or {}),
            connection=connection,
        )
        email.attach_alternative(message.html, "text/html")
    else:
        email = EmailMessage(
            subject=message.subject or "",
            body=message.text or "",
            from_email=from_value,
            to=list(message.to or []),
            cc=list(message.cc or []),
            bcc=list(message.bcc or []),
            reply_to=list(message.reply_to or []),
            headers=dict(message.headers or {}),
            connection=connection,
        )
    for att in message.attachments or []:
        email.attach(
            att.get("name") or "attachment",
            att.get("content") or b"",
            att.get("mimetype") or "application/octet-stream",
        )
    return email


class SmtpProvider(BaseEmailProvider):
    kind = "smtp"

    def _connection(self, fail_silently=False):
        config = self.config
        return get_connection(
            backend=SMTP_BACKEND,
            host=config.smtp_host,
            port=config.smtp_port or 587,
            username=config.smtp_username or None,
            password=config.effective_smtp_password or None,
            use_tls=config.smtp_use_tls,
            use_ssl=config.smtp_use_ssl,
            timeout=config.smtp_timeout or self.timeout,
            fail_silently=fail_silently,
        )

    def send(self, message):
        sender_name, sender_email = self.sender_for(message)
        try:
            connection = self._connection()
            email = _build_message(message, sender_name, sender_email, connection)
            sent = email.send(fail_silently=False)
        except smtplib.SMTPAuthenticationError as exc:
            return ProviderResult(
                accepted=False, category=PERMANENT_PROVIDER,
                error_message=sanitize_error(str(exc), self.config.secret_values),
            )
        except smtplib.SMTPRecipientsRefused as exc:
            return ProviderResult(
                accepted=False, category="permanent_recipient",
                error_message=sanitize_error(str(exc), self.config.secret_values),
            )
        except smtplib.SMTPException as exc:
            text = str(exc)
            # SMTP reply codes: 5xx permanent for this provider/message, 4xx temporary.
            code = getattr(exc, "smtp_code", None)
            category = PERMANENT_MESSAGE if (code and 500 <= code < 600) else TEMPORARY
            return ProviderResult(
                accepted=False, category=category,
                error_message=sanitize_error(text, self.config.secret_values),
            )
        except (TimeoutError, OSError) as exc:
            # Connect-stage failure (incl. Render Free's blocked SMTP ports timing
            # out): nothing was submitted, so falling back cannot duplicate.
            return ProviderResult(
                accepted=False, category=TEMPORARY,
                error_message=sanitize_error(str(exc), self.config.secret_values),
            )
        except Exception as exc:  # Django wraps some socket errors
            return ProviderResult(
                accepted=False, category=TEMPORARY,
                error_message=sanitize_error(str(exc), self.config.secret_values),
            )
        if sent:
            return ProviderResult(accepted=True, category=ACCEPTED)
        return ProviderResult(
            accepted=False, category=TEMPORARY,
            error_message="SMTP backend reported 0 messages sent.",
        )

    def test_connection(self):
        valid, message = self.validate_configuration()
        if not valid:
            return False, message
        config = self.config
        timeout = config.smtp_timeout or self.timeout
        try:
            if config.smtp_use_ssl:
                server = smtplib.SMTP_SSL(config.smtp_host, config.smtp_port, timeout=timeout)
            else:
                server = smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=timeout)
            try:
                server.ehlo()
                if config.smtp_use_tls and not config.smtp_use_ssl:
                    server.starttls()
                    server.ehlo()
                if config.smtp_username:
                    server.login(config.smtp_username, config.effective_smtp_password or "")
            finally:
                server.quit()
        except smtplib.SMTPAuthenticationError:
            return False, "SMTP server rejected the credentials."
        except (TimeoutError, OSError) as exc:
            return False, f"SMTP server unreachable: {sanitize_error(str(exc), self.config.secret_values)}"
        except smtplib.SMTPException as exc:
            return False, f"SMTP negotiation failed: {sanitize_error(str(exc), self.config.secret_values)}"
        return True, "SMTP connection and login succeeded."


class ConsoleProvider(BaseEmailProvider):
    """Development transport: writes to the server log. Accepted locally,
    never presented as a real provider — attempts record kind=console."""

    kind = "console"

    def send(self, message):
        sender_name, sender_email = self.sender_for(message)
        connection = get_connection(backend=CONSOLE_BACKEND, fail_silently=True)
        email = _build_message(message, sender_name, sender_email or message.from_email, connection)
        sent = email.send(fail_silently=True)
        if sent:
            return ProviderResult(accepted=True, category=ACCEPTED)
        return ProviderResult(accepted=False, category=TEMPORARY, error_message="Console backend sent 0 messages.")
