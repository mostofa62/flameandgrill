"""Mailjet Send API v3.1 adapter.

Verified against current Mailjet docs: ``POST https://api.mailjet.com/v3.1/send``
with HTTP Basic auth (API key public/secret), a ``Messages`` array whose items
carry ``From``/``To``/``Cc``/``Bcc``/``ReplyTo`` objects, ``Subject``,
``TextPart``/``HTMLPart`` and ``Attachments`` as
``{ContentType, Filename, Base64Content}``. Correlation uses ``CustomId``
(max 64 chars in the v3 tagging docs; a delivery UUID is 36) which Mailjet
echoes back in event callbacks. Success is HTTP 201/200 with
``Messages[0].Status == "success"`` and per-recipient ``MessageUUID`` /
``MessageID``; rate limiting is HTTP 429 with exponential-backoff retry.
"""

import base64

from .base import (
    PERMANENT_MESSAGE,
    PERMANENT_PROVIDER,
    PERMANENT_RECIPIENT,
    TEMPORARY,
    BaseEmailProvider,
    ProviderResult,
    ProviderTransportError,
    address_objects,
    classify_http_status,
    retry_after_seconds,
    sanitize_error,
)

SEND_URL = "https://api.mailjet.com/v3.1/send"
SENDER_URL = "https://api.mailjet.com/v3/sender"


def _basic_auth(api_key, api_secret):
    token = base64.b64encode(f"{api_key}:{api_secret}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


class MailjetProvider(BaseEmailProvider):
    kind = "mailjet"

    def send(self, message):
        sender_name, sender_email = self.sender_for(message)
        item = {
            "From": {"Email": sender_email, "Name": sender_name},
            "To": [{"Email": a["email"], **({"Name": a["name"]} if a.get("name") else {})} for a in address_objects(message.to)],
            "Subject": message.subject or "",
        }
        cc = address_objects(message.cc)
        if cc:
            item["Cc"] = [{"Email": a["email"], **({"Name": a["name"]} if a.get("name") else {})} for a in cc]
        bcc = address_objects(message.bcc)
        if bcc:
            item["Bcc"] = [{"Email": a["email"], **({"Name": a["name"]} if a.get("name") else {})} for a in bcc]
        reply_to = address_objects(message.reply_to)
        if reply_to:
            first = reply_to[0]
            item["ReplyTo"] = {"Email": first["email"], **({"Name": first["name"]} if first.get("name") else {})}
        if message.text:
            item["TextPart"] = message.text
        if message.html:
            item["HTMLPart"] = message.html
        if message.attachments:
            item["Attachments"] = [
                {
                    "ContentType": att.get("mimetype") or "application/octet-stream",
                    "Filename": att.get("name") or "attachment",
                    "Base64Content": base64.b64encode(att.get("content") or b"").decode("ascii"),
                }
                for att in message.attachments
            ]
        headers = dict(message.headers or {})
        if message.delivery_uuid:
            item["CustomId"] = str(message.delivery_uuid)[:64]
            headers.setdefault("X-FG-Delivery-Id", str(message.delivery_uuid))
        if headers:
            item["Headers"] = headers

        auth = _basic_auth(self.config.effective_api_key, self.config.effective_api_secret)
        try:
            status, payload, text, response_headers = self._request_json(
                "POST", SEND_URL, payload={"Messages": [item]}, auth=auth
            )
        except ProviderTransportError as exc:
            return self._result_from_transport_error(exc)

        result = self.normalize_response(status, payload)
        result.retry_after_seconds = retry_after_seconds(response_headers)
        if result.accepted:
            messages = payload.get("Messages") or []
            first = messages[0] if messages else {}
            if str(first.get("Status", "")).lower() != "success":
                errors = first.get("Errors") or []
                error_text = " ".join(
                    str(e.get("ErrorMessage") or e.get("Message") or "") for e in errors if isinstance(e, dict)
                ) or text
                result.accepted = False
                result.category = classify_http_status(status or 400, error_text)
                result.error_message = sanitize_error(error_text, self.config.secret_values)
                return result
            recipients = first.get("To") or first.get("Cc") or first.get("Bcc") or []
            if recipients:
                result.provider_message_id = str(
                    recipients[0].get("MessageUUID") or recipients[0].get("MessageID") or ""
                )
        else:
            error_text = (
                payload.get("ErrorMessage")
                or payload.get("errorMessage")
                or text
            )
            # Mailjet v3.1 per-message errors can arrive with a 201 wrapper.
            messages = payload.get("Messages") or []
            if messages and isinstance(messages[0], dict) and messages[0].get("Errors"):
                error_text = " ".join(
                    str(e.get("ErrorMessage") or "") for e in messages[0]["Errors"] if isinstance(e, dict)
                ) or error_text
            result.category = classify_http_status(status, str(error_text))
            result.error_message = sanitize_error(str(error_text), self.config.secret_values)
        return result

    def normalize_response(self, status, payload):
        result = ProviderResult(http_status=status)
        if 200 <= status < 300:
            result.accepted = True
            result.category = "accepted"
            return result
        text = ""
        if isinstance(payload, dict):
            text = str(payload.get("ErrorMessage") or payload.get("errorMessage") or "")
        result.category = classify_http_status(status, text)
        result.error_message = sanitize_error(text, self.config.secret_values)
        return result

    def test_connection(self):
        valid, message = self.validate_configuration()
        if not valid:
            return False, message
        auth = _basic_auth(self.config.effective_api_key, self.config.effective_api_secret)
        try:
            status, _payload, text, _headers = self._request_json("GET", SENDER_URL, auth=auth)
        except ProviderTransportError as exc:
            return False, f"Mailjet unreachable: {sanitize_error(str(exc), self.config.secret_values)}"
        if status == 200:
            return True, "Mailjet credentials accepted."
        if status in (401, 403):
            return False, "Mailjet rejected the API key/secret (401/403)."
        return False, f"Mailjet sender check returned HTTP {status}; verify credentials and sender."


# Re-exported for tests / dispatcher classification checks.
__all__ = ["MailjetProvider", "PERMANENT_MESSAGE", "PERMANENT_PROVIDER", "PERMANENT_RECIPIENT", "TEMPORARY"]
