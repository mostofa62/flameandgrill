"""Brevo transactional email adapter.

Verified against current Brevo docs: ``POST https://api.brevo.com/v3/smtp/email``
with the API key in the ``api-key`` header. Payload carries ``sender``
({name, email}, must be a registered/verified sender), ``to``/``cc``/``bcc``
({email, name}), ``replyTo``, ``subject``, ``textContent`` and/or
``htmlContent``, ``attachment`` as ``{name, content (base64)}`` (URL form is
not used — content is already in hand), custom ``headers`` and ``tags``.
Success is HTTP 201 ``{"messageId": "<...>"}``. The delivery UUID rides in
``tags`` (echoed in webhook payloads) and an ``IdempotencyKey`` header, which
Brevo documents as a supported custom header.
"""

import base64

from .base import (
    BaseEmailProvider,
    ProviderTransportError,
    address_objects,
    classify_http_status,
    retry_after_seconds,
    sanitize_error,
)

SEND_URL = "https://api.brevo.com/v3/smtp/email"
ACCOUNT_URL = "https://api.brevo.com/v3/account"


def _recipients(values):
    return [
        {"email": a["email"], **({"name": a["name"]} if a.get("name") else {})}
        for a in address_objects(values)
    ]


class BrevoProvider(BaseEmailProvider):
    kind = "brevo"

    def _headers(self):
        return {
            "api-key": self.config.effective_api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def send(self, message):
        sender_name, sender_email = self.sender_for(message)
        payload = {
            "sender": {"email": sender_email, **({"name": sender_name} if sender_name else {})},
            "to": _recipients(message.to),
            "subject": message.subject or "",
        }
        cc = _recipients(message.cc)
        if cc:
            payload["cc"] = cc
        bcc = _recipients(message.bcc)
        if bcc:
            payload["bcc"] = bcc
        reply_to = _recipients(message.reply_to)
        if reply_to:
            payload["replyTo"] = reply_to[0]
        if message.html:
            payload["htmlContent"] = message.html
        if message.text:
            payload["textContent"] = message.text
        if message.attachments:
            payload["attachment"] = [
                {
                    "name": att.get("name") or "attachment",
                    "content": base64.b64encode(att.get("content") or b"").decode("ascii"),
                }
                for att in message.attachments
            ]
        headers = dict(message.headers or {})
        if message.delivery_uuid:
            headers.setdefault("X-FG-Delivery-Id", str(message.delivery_uuid))
            headers.setdefault("IdempotencyKey", str(message.delivery_uuid))
            payload["tags"] = [str(message.delivery_uuid)]
        if headers:
            payload["headers"] = headers

        try:
            status, response, text, response_headers = self._request_json(
                "POST", SEND_URL, payload=payload, headers=self._headers()
            )
        except ProviderTransportError as exc:
            return self._result_from_transport_error(exc)

        result = self.normalize_response(status, response)
        result.retry_after_seconds = retry_after_seconds(response_headers)
        if result.accepted:
            message_id = str(response.get("messageId") or response.get("message_id") or "")
            result.provider_message_id = message_id.strip("<>")
        else:
            error_text = (
                response.get("message")
                or response.get("code")
                or text
            )
            result.category = classify_http_status(status, str(error_text))
            result.error_message = sanitize_error(str(error_text), self.config.secret_values)
        return result

    def test_connection(self):
        valid, message = self.validate_configuration()
        if not valid:
            return False, message
        try:
            status, _payload, _text, _headers = self._request_json(
                "GET", ACCOUNT_URL, headers=self._headers()
            )
        except ProviderTransportError as exc:
            return False, f"Brevo unreachable: {sanitize_error(str(exc), self.config.secret_values)}"
        if status == 200:
            return True, "Brevo API key accepted."
        if status in (401, 403):
            return False, "Brevo rejected the API key (401/403)."
        return False, f"Brevo account check returned HTTP {status}."
