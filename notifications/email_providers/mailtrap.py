"""Mailtrap transactional (Email Live Sending) adapter.

Verified against current Mailtrap docs/OpenAPI: ``POST
https://send.api.mailtrap.io/api/send`` (the transactional stream, not bulk)
with the API token sent as ``Authorization: Bearer <token>`` and also as the
``Api-Token`` header named by the OpenAPI security scheme. Payload addresses
are ``{email, name}`` objects for ``from``/``to``/``cc``/``bcc``/``reply_to``;
correlate webhooks with ``custom_variables: {delivery_uuid}`` and the
``category`` field; attachments are ``{filename, type, content (base64),
disposition, content_id}``. Success is HTTP 200 ``{success: true,
message_ids: [...]}`` (one id per recipient; the first is stored).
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

SEND_URL = "https://send.api.mailtrap.io/api/send"


class MailtrapProvider(BaseEmailProvider):
    kind = "mailtrap"

    def _auth_headers(self):
        token = self.config.effective_api_token
        return {"Authorization": f"Bearer {token}", "Api-Token": token}

    def send(self, message):
        sender_name, sender_email = self.sender_for(message)
        payload = {
            "from": {"email": sender_email, **({"name": sender_name} if sender_name else {})},
            "to": address_objects(message.to),
            "subject": message.subject or "",
        }
        cc = address_objects(message.cc)
        if cc:
            payload["cc"] = cc
        bcc = address_objects(message.bcc)
        if bcc:
            payload["bcc"] = bcc
        reply_to = address_objects(message.reply_to)
        if reply_to:
            payload["reply_to"] = reply_to[0]
        if message.text:
            payload["text"] = message.text
        if message.html:
            payload["html"] = message.html
        if message.category:
            payload["category"] = message.category[:255]
        if message.attachments:
            payload["attachments"] = [
                {
                    "filename": att.get("name") or "attachment",
                    "type": att.get("mimetype") or "application/octet-stream",
                    "content": base64.b64encode(att.get("content") or b"").decode("ascii"),
                    "disposition": "attachment",
                }
                for att in message.attachments
            ]
        headers = dict(message.headers or {})
        if message.delivery_uuid:
            headers.setdefault("X-FG-Delivery-Id", str(message.delivery_uuid))
        if headers:
            payload["headers"] = headers
        if message.delivery_uuid:
            payload["custom_variables"] = {"delivery_uuid": str(message.delivery_uuid)}

        try:
            status, response, text, response_headers = self._request_json(
                "POST", SEND_URL, payload=payload, headers=self._auth_headers()
            )
        except ProviderTransportError as exc:
            return self._result_from_transport_error(exc)

        result = self.normalize_response(status, response)
        result.retry_after_seconds = retry_after_seconds(response_headers)
        if result.accepted:
            if response.get("success") is False:
                result.accepted = False
                result.category = classify_http_status(status or 400, text)
                result.error_message = sanitize_error(text, self.config.secret_values)
                return result
            ids = response.get("message_ids") or response.get("messageIds") or []
            if ids:
                result.provider_message_id = str(ids[0])
        else:
            error_text = (
                response.get("message")
                or response.get("error")
                or str(response.get("errors") or "")
                or text
            )
            result.category = classify_http_status(status, str(error_text))
            result.error_message = sanitize_error(str(error_text), self.config.secret_values)
        return result

    def test_connection(self):
        # Mailtrap documents no lightweight account-ping endpoint for the
        # sending token; a configuration check plus a real test email (Admin
        # -> Send test email) is the honest verification path.
        valid, message = self.validate_configuration()
        if not valid:
            return False, message
        return True, "Mailtrap token present. Use 'Send test email' for a live check (no ping endpoint)."
