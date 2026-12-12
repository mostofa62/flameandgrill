"""Google Gmail API provider (OAuth2).

Verified shape: exchange a refresh token at ``POST
https://oauth2.googleapis.com/token`` for a short-lived access token, then
``POST https://gmail.googleapis.com/gmail/v1/users/{userId}/messages/send``
with ``{"raw": <base64url MIME>}``; success is HTTP 200 ``{"id": ...,
"threadId": ...}`` where ``id`` is the provider message id.

Credential mapping on the ProviderConfig row (all write-only in admin):
``api_key`` = OAuth2 client ID, ``api_secret`` = OAuth2 client secret,
``api_token`` = refresh token; env fallbacks ``GOOGLE_CLIENT_ID``,
``GOOGLE_CLIENT_SECRET``, ``GOOGLE_REFRESH_TOKEN``. ``sender_email`` must be
the Google account that authorized the refresh token (or an alias it may
send as); a send-only scope (``auth/gmail.send``) is sufficient. There are
no Gmail delivery webhooks — deliveries stay ``accepted`` unless Gmail
itself reports a per-recipient failure in the send response.
"""

import base64
import json
import urllib.parse
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr

from .base import (
    ACCEPTED,
    PERMANENT_PROVIDER,
    TEMPORARY,
    BaseEmailProvider,
    ProviderResult,
    ProviderTransportError,
    classify_http_status,
    retry_after_seconds,
    sanitize_error,
)

TOKEN_URL = "https://oauth2.googleapis.com/token"
PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
SEND_URL_TEMPLATE = "https://gmail.googleapis.com/gmail/v1/users/{user_id}/messages/send"


class GmailProvider(BaseEmailProvider):
    kind = "gmail"

    def _access_token(self):
        """Exchange the refresh token. Raises ProviderTransportError on network failure."""
        body = urllib.parse.urlencode(
            {
                "grant_type": "refresh_token",
                "client_id": self.config.effective_api_key,
                "client_secret": self.config.effective_api_secret,
                "refresh_token": self.config.effective_api_token,
            }
        ).encode("utf-8")
        status, text, _headers = self._transport(
            "POST",
            TOKEN_URL,
            {"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "FlameGrill-Email/1.0"},
            body,
        )
        try:
            payload = json.loads(text) if text else {}
        except ValueError:
            payload = {}
        if status != 200 or not payload.get("access_token"):
            error = payload.get("error_description") or payload.get("error") or text
            category = PERMANENT_PROVIDER if status in (400, 401, 403) else classify_http_status(status, str(error))
            raise _TokenRejected(category, sanitize_error(str(error), self.config.secret_values), status)
        return payload["access_token"]

    def _build_mime(self, message, sender_name, sender_email):
        mime = MimeMessage()
        mime["From"] = formataddr((sender_name, sender_email)) if sender_name else sender_email
        mime["To"] = ", ".join(str(v) for v in message.to or [])
        if message.cc:
            mime["Cc"] = ", ".join(str(v) for v in message.cc or [])
        if message.bcc:
            mime["Bcc"] = ", ".join(str(v) for v in message.bcc or [])
        if message.reply_to:
            mime["Reply-To"] = ", ".join(str(v) for v in message.reply_to or [])
        mime["Subject"] = message.subject or ""
        if message.delivery_uuid:
            mime["X-FG-Delivery-Id"] = str(message.delivery_uuid)
        for key, value in (message.headers or {}).items():
            if key.lower() not in {"from", "to", "cc", "bcc", "reply-to", "subject"}:
                mime[key] = str(value)
        mime.set_content(message.text or "")
        if message.html:
            mime.add_alternative(message.html, subtype="html")
        for att in message.attachments or []:
            mime.add_attachment(
                att.get("content") or b"",
                maintype=(att.get("mimetype") or "application/octet-stream").split("/")[0],
                subtype=(att.get("mimetype") or "application/octet-stream").split("/", 1)[-1],
                filename=att.get("name") or "attachment",
            )
        return mime

    def send(self, message):
        sender_name, sender_email = self.sender_for(message)
        user_id = sender_email or "me"
        try:
            token = self._access_token()
        except _TokenRejected as exc:
            return ProviderResult(accepted=False, category=exc.category, http_status=exc.status, error_message=exc.error)
        except ProviderTransportError as exc:
            # The mailbox was never contacted about this message: safe to fall back.
            return ProviderResult(
                accepted=False, category=TEMPORARY,
                error_message=sanitize_error(str(exc), self.config.secret_values),
            )

        mime = self._build_mime(message, sender_name, sender_email)
        raw = base64.urlsafe_b64encode(mime.as_bytes()).decode("ascii")
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "FlameGrill-Email/1.0",
        }
        url = SEND_URL_TEMPLATE.format(user_id=urllib.parse.quote(user_id, safe="@"))
        try:
            status, text, response_headers = self._transport(
                "POST", url, headers, json.dumps({"raw": raw}).encode("utf-8")
            )
        except ProviderTransportError as exc:
            return self._result_from_transport_error(exc)
        try:
            payload = json.loads(text) if text else {}
        except ValueError:
            payload = {}

        result = ProviderResult(http_status=status)
        result.retry_after_seconds = retry_after_seconds(response_headers)
        if status == 200 and payload.get("id"):
            result.accepted = True
            result.category = ACCEPTED
            result.provider_message_id = str(payload["id"])
            return result
        error = payload.get("error") or {}
        if isinstance(error, dict):
            error_text = str(error.get("message") or error.get("status") or text)
        else:
            error_text = text
        result.category = classify_http_status(status, error_text)
        result.error_message = sanitize_error(error_text, self.config.secret_values)
        return result

    def test_connection(self):
        valid, message = self.validate_configuration()
        if not valid:
            return False, message
        try:
            token = self._access_token()
        except _TokenRejected as exc:
            return False, f"Google OAuth2 rejected the credentials: {exc.error}"
        except ProviderTransportError as exc:
            return False, f"Google token endpoint unreachable: {sanitize_error(str(exc), self.config.secret_values)}"
        try:
            status, text, _headers = self._transport(
                "GET", PROFILE_URL, {"Authorization": f"Bearer {token}", "User-Agent": "FlameGrill-Email/1.0"}, None
            )
        except ProviderTransportError as exc:
            return False, f"Gmail API unreachable: {sanitize_error(str(exc), self.config.secret_values)}"
        if status == 200:
            try:
                email_address = json.loads(text).get("emailAddress", "")
            except ValueError:
                email_address = ""
            return True, f"Google credentials accepted ({email_address or 'profile readable'})."
        if status in (401, 403):
            return False, "Gmail API rejected the access token (401/403); check the refresh token and scopes."
        return False, f"Gmail profile check returned HTTP {status}."


class _TokenRejected(Exception):
    def __init__(self, category, error, status=None):
        super().__init__(error)
        self.category = category
        self.error = error
        self.status = status
