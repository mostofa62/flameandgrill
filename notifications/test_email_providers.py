"""Provider adapter tests: payloads, auth headers and response normalization.

Transports are stubbed at ``_transport`` — no real HTTP, no real sends.
"""

import base64
import json
import smtplib
from unittest.mock import patch

from django.test import SimpleTestCase

from notifications.email_providers import (
    PERMANENT_PROVIDER,
    PERMANENT_RECIPIENT,
    RATE_LIMITED,
    TEMPORARY,
    UNCERTAIN,
    NormalizedMessage,
)
from notifications.email_providers.base import ProviderTransportError, classify_http_status
from notifications.email_providers.brevo import BrevoProvider
from notifications.email_providers.mailjet import MailjetProvider
from notifications.email_providers.mailtrap import MailtrapProvider
from notifications.email_providers.smtp_provider import ConsoleProvider, SmtpProvider
from notifications.models import ProviderConfig


def make_config(kind, **kwargs):
    defaults = {
        "kind": kind,
        "sender_email": "orders@example.com",
        "sender_name": "Flame & Grill",
    }
    if kind == "mailjet":
        defaults.update(api_key="mj-key", api_secret="mj-secret")
    elif kind == "brevo":
        defaults.update(api_key="xkeysib-test")
    elif kind == "mailtrap":
        defaults.update(api_token="mt-token")
    elif kind == "smtp":
        defaults.update(
            smtp_host="smtp.example.com",
            smtp_port=587,
            smtp_username="orders@example.com",
            smtp_password="smtp-pass",
            smtp_timeout=5,
        )
    defaults.update(kwargs)
    return ProviderConfig(**defaults)


def sample_message(**overrides):
    message = NormalizedMessage(
        delivery_uuid="12345678-1234-5678-1234-567812345678",
        category="order_confirmation",
        from_email="ignored@example.com",
        to=["Customer <customer@example.com>"],
        cc=["cc@example.com"],
        bcc=["bcc@example.com"],
        reply_to=["Reply <reply@example.com>"],
        subject="Your order",
        text="Plain body",
        html="<p>HTML body</p>",
        attachments=[{"name": "receipt.txt", "mimetype": "text/plain", "content": b"hello"}],
        headers={"X-Custom": "1"},
    )
    for key, value in overrides.items():
        setattr(message, key, value)
    return message


def stub_transport(provider, status, payload, headers=None):
    captured = {}

    def fake_transport(method, url, request_headers, body_bytes, timeout=None):
        captured["method"] = method
        captured["url"] = url
        captured["headers"] = request_headers
        captured["payload"] = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
        return status, json.dumps(payload), headers or {}

    provider._transport = fake_transport
    return captured


class MailjetProviderTests(SimpleTestCase):
    def test_payload_auth_and_success(self):
        provider = MailjetProvider(make_config("mailjet"))
        captured = stub_transport(
            provider,
            201,
            {"Messages": [{"Status": "success", "To": [{"Email": "customer@example.com", "MessageUUID": "uuid-1", "MessageID": 42}]}]},
        )
        result = provider.send(sample_message())
        self.assertTrue(result.accepted)
        self.assertEqual(result.provider_message_id, "uuid-1")
        expected_auth = "Basic " + base64.b64encode(b"mj-key:mj-secret").decode()
        self.assertEqual(captured["headers"]["Authorization"], expected_auth)
        self.assertEqual(captured["url"], "https://api.mailjet.com/v3.1/send")
        item = captured["payload"]["Messages"][0]
        self.assertEqual(item["From"], {"Email": "orders@example.com", "Name": "Flame & Grill"})
        self.assertEqual(item["To"], [{"Email": "customer@example.com", "Name": "Customer"}])
        self.assertEqual(item["Cc"], [{"Email": "cc@example.com"}])
        self.assertEqual(item["Bcc"], [{"Email": "bcc@example.com"}])
        self.assertEqual(item["ReplyTo"], {"Email": "reply@example.com", "Name": "Reply"})
        self.assertEqual(item["TextPart"], "Plain body")
        self.assertEqual(item["HTMLPart"], "<p>HTML body</p>")
        self.assertEqual(item["CustomId"], "12345678-1234-5678-1234-567812345678")
        attachment = item["Attachments"][0]
        self.assertEqual(attachment["Filename"], "receipt.txt")
        self.assertEqual(base64.b64decode(attachment["Base64Content"]), b"hello")

    def test_auth_failure_is_permanent_provider(self):
        provider = MailjetProvider(make_config("mailjet"))
        stub_transport(provider, 401, {"ErrorMessage": "invalid api key", "StatusCode": 401})
        result = provider.send(sample_message())
        self.assertFalse(result.accepted)
        self.assertEqual(result.category, PERMANENT_PROVIDER)
        self.assertNotIn("mj-secret", result.error_message)

    def test_rate_limit(self):
        provider = MailjetProvider(make_config("mailjet"))
        stub_transport(provider, 429, {"ErrorMessage": "too many requests"}, headers={"Retry-After": "30"})
        result = provider.send(sample_message())
        self.assertEqual(result.category, RATE_LIMITED)
        self.assertEqual(result.retry_after_seconds, 30)

    def test_timeout_is_uncertain(self):
        provider = MailjetProvider(make_config("mailjet"))

        def boom(*args, **kwargs):
            raise ProviderTransportError("timed out", "timeout")

        provider._transport = boom
        result = provider.send(sample_message())
        self.assertEqual(result.category, UNCERTAIN)


class MailtrapProviderTests(SimpleTestCase):
    def test_payload_auth_and_success(self):
        provider = MailtrapProvider(make_config("mailtrap"))
        captured = stub_transport(provider, 200, {"success": True, "message_ids": ["mt-1", "mt-2"]})
        result = provider.send(sample_message())
        self.assertTrue(result.accepted)
        self.assertEqual(result.provider_message_id, "mt-1")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer mt-token")
        self.assertEqual(captured["headers"]["Api-Token"], "mt-token")
        payload = captured["payload"]
        self.assertEqual(payload["from"]["email"], "orders@example.com")
        self.assertEqual(payload["to"], [{"email": "customer@example.com", "name": "Customer"}])
        self.assertEqual(payload["cc"], [{"email": "cc@example.com"}])
        self.assertEqual(payload["bcc"], [{"email": "bcc@example.com"}])
        self.assertEqual(payload["reply_to"]["email"], "reply@example.com")
        self.assertEqual(payload["custom_variables"], {"delivery_uuid": "12345678-1234-5678-1234-567812345678"})
        self.assertEqual(payload["category"], "order_confirmation")
        self.assertEqual(base64.b64decode(payload["attachments"][0]["content"]), b"hello")

    def test_server_error_is_temporary(self):
        provider = MailtrapProvider(make_config("mailtrap"))
        stub_transport(provider, 500, {"message": "internal error"})
        result = provider.send(sample_message())
        self.assertEqual(result.category, TEMPORARY)

    def test_invalid_recipient(self):
        provider = MailtrapProvider(make_config("mailtrap"))
        stub_transport(provider, 400, {"errors": ["invalid email address recipient"]})
        result = provider.send(sample_message())
        self.assertIn(result.category, (PERMANENT_RECIPIENT, "permanent_message"))


class BrevoProviderTests(SimpleTestCase):
    def test_payload_auth_and_success(self):
        provider = BrevoProvider(make_config("brevo"))
        captured = stub_transport(provider, 201, {"messageId": "<abc123@relay.example>"})
        result = provider.send(sample_message())
        self.assertTrue(result.accepted)
        self.assertEqual(result.provider_message_id, "abc123@relay.example")
        self.assertEqual(captured["headers"]["api-key"], "xkeysib-test")
        payload = captured["payload"]
        self.assertEqual(payload["sender"], {"email": "orders@example.com", "name": "Flame & Grill"})
        self.assertEqual(payload["to"], [{"email": "customer@example.com", "name": "Customer"}])
        self.assertEqual(payload["cc"], [{"email": "cc@example.com"}])
        self.assertEqual(payload["replyTo"]["email"], "reply@example.com")
        self.assertEqual(payload["htmlContent"], "<p>HTML body</p>")
        self.assertEqual(payload["textContent"], "Plain body")
        self.assertEqual(payload["tags"], ["12345678-1234-5678-1234-567812345678"])
        self.assertEqual(payload["headers"]["IdempotencyKey"], "12345678-1234-5678-1234-567812345678")
        self.assertEqual(base64.b64decode(payload["attachment"][0]["content"]), b"hello")

    def test_invalid_sender_is_provider_permanent(self):
        provider = BrevoProvider(make_config("brevo"))
        stub_transport(provider, 400, {"code": "invalid_parameter", "message": "Sender not authorized; invalid from address"})
        result = provider.send(sample_message())
        self.assertEqual(result.category, PERMANENT_PROVIDER)


class ClassificationTests(SimpleTestCase):
    def test_http_classification(self):
        self.assertEqual(classify_http_status(429), RATE_LIMITED)
        self.assertEqual(classify_http_status(503), TEMPORARY)
        self.assertEqual(classify_http_status(401), PERMANENT_PROVIDER)
        self.assertEqual(classify_http_status(400, "invalid email recipient"), PERMANENT_RECIPIENT)
        self.assertEqual(classify_http_status(408), UNCERTAIN)


class FakeConnection:
    def __init__(self):
        self.messages = []

    def send_messages(self, messages):
        self.messages.extend(messages)
        return len(messages)


class SmtpAndConsoleProviderTests(SimpleTestCase):
    def test_smtp_send_with_html_alternative(self):
        provider = SmtpProvider(make_config("smtp"))
        connection = FakeConnection()
        with patch("notifications.email_providers.smtp_provider.get_connection", return_value=connection):
            result = provider.send(sample_message())
        self.assertTrue(result.accepted)
        self.assertEqual(len(connection.messages), 1)
        message = connection.messages[0]
        self.assertEqual(message.to, ["Customer <customer@example.com>"])
        self.assertEqual(message.cc, ["cc@example.com"])
        self.assertTrue(any(alt[1] == "text/html" for alt in message.alternatives))

    def test_smtp_auth_failure_is_permanent_provider(self):
        provider = SmtpProvider(make_config("smtp"))

        class AuthFailingConnection(FakeConnection):
            def send_messages(self, messages):
                raise smtplib.SMTPAuthenticationError(535, b"authentication failed")

        with patch(
            "notifications.email_providers.smtp_provider.get_connection",
            return_value=AuthFailingConnection(),
        ):
            result = provider.send(sample_message())
        self.assertEqual(result.category, PERMANENT_PROVIDER)

    def test_console_provider_accepts(self):
        provider = ConsoleProvider(make_config("console", sender_email="orders@example.com"))
        result = provider.send(sample_message(to=["dev@example.com"], cc=[], bcc=[], attachments=[]))
        self.assertTrue(result.accepted)
