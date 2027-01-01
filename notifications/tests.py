"""Tests for direct email delivery (Gmail API / SMTP / console) and order email content."""

import base64
import json
from unittest.mock import MagicMock, patch

from django.core.mail import EmailMessage
from django.test import SimpleTestCase, override_settings

from notifications.backends import GmailAPIEmailBackend, GmailAPIError, build_backend
from notifications.forms import EmailSettingForm
from notifications.models import EmailSetting
from notifications.outbox import email_context


def setting(**kwargs):
    return EmailSetting(**kwargs)


class BuildBackendTests(SimpleTestCase):
    @override_settings(
        GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET="", GOOGLE_REFRESH_TOKEN=""
    )
    def test_gmail_api_mode_uses_gmail_backend(self):
        s = setting(
            mode=EmailSetting.GMAIL_API,
            from_address="orders@example.com",
            google_client_id="cid",
            google_client_secret="csecret",
            google_refresh_token="rtoken",
        )
        self.assertIsInstance(build_backend(s), GmailAPIEmailBackend)

    @override_settings(
        GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET="", GOOGLE_REFRESH_TOKEN=""
    )
    def test_incomplete_gmail_api_falls_back_to_console(self):
        s = setting(mode=EmailSetting.GMAIL_API, from_address="orders@example.com")
        backend = build_backend(s)
        self.assertIn("console", backend.__class__.__module__)

    def test_smtp_mode_uses_smtp_backend(self):
        s = setting(
            mode=EmailSetting.SMTP,
            from_address="orders@example.com",
            host="smtp.example.com",
            password="secret",
        )
        self.assertIn("smtp", build_backend(s).__class__.__module__)

    def test_env_fallback_supplies_google_credentials(self):
        s = setting(mode=EmailSetting.GMAIL_API, from_address="orders@example.com")
        with override_settings(
            GOOGLE_CLIENT_ID="env-id",
            GOOGLE_CLIENT_SECRET="env-secret",
            GOOGLE_REFRESH_TOKEN="env-token",
        ):
            self.assertTrue(s.is_gmail_ready)
            self.assertIsInstance(build_backend(s), GmailAPIEmailBackend)


class GmailAPIEmailBackendTests(SimpleTestCase):
    def _backend(self):
        s = setting(
            mode=EmailSetting.GMAIL_API,
            from_address="orders@example.com",
            google_client_id="cid",
            google_client_secret="csecret",
            google_refresh_token="rtoken",
        )
        return GmailAPIEmailBackend(s)

    @patch("notifications.backends.urlopen")
    def test_sends_base64_encoded_message_with_bearer_token(self, mock_urlopen):
        token_response = MagicMock()
        token_response.__enter__.return_value.read.return_value = json.dumps(
            {"access_token": "access-123"}
        ).encode()
        send_response = MagicMock()
        send_response.__enter__.return_value.read.return_value = json.dumps(
            {"id": "msg-1"}
        ).encode()
        mock_urlopen.side_effect = [token_response, send_response]

        backend = self._backend()
        count = backend.send_messages(
            [EmailMessage("Order confirmed", "Hello!", "orders@example.com", ["guest@example.com"])]
        )

        self.assertEqual(count, 1)
        self.assertEqual(mock_urlopen.call_count, 2)
        token_request, send_request = [call.args[0] for call in mock_urlopen.call_args_list]
        self.assertIn("oauth2.googleapis.com/token", token_request.full_url)
        self.assertIn("grant_type=refresh_token", token_request.data.decode())
        self.assertEqual(send_request.full_url, "https://gmail.googleapis.com/gmail/v1/users/me/messages/send")
        self.assertEqual(send_request.headers["Authorization"], "Bearer access-123")
        payload = json.loads(send_request.data.decode())
        raw = base64.urlsafe_b64decode(payload["raw"] + "=" * (-len(payload["raw"]) % 4))
        self.assertIn(b"Order confirmed", raw)
        self.assertIn(b"Hello!", raw)
        self.assertIn(b"guest@example.com", raw)

    @patch("notifications.backends.urlopen")
    def test_token_failure_raises_gmail_api_error(self, mock_urlopen):
        mock_urlopen.side_effect = OSError("network down")
        with self.assertRaises(GmailAPIError):
            self._backend().access_token()


class EmailSettingFormTests(SimpleTestCase):
    def test_gmail_api_requires_google_fields(self):
        form = EmailSettingForm(
            data={"mode": EmailSetting.GMAIL_API, "from_address": "orders@example.com"},
            instance=setting(),
        )
        self.assertFalse(form.is_valid())
        for field in ("google_client_id", "google_client_secret", "google_refresh_token"):
            self.assertIn(field, form.errors)

    def test_smtp_requires_smtp_fields(self):
        form = EmailSettingForm(
            data={"mode": EmailSetting.SMTP, "from_address": "orders@example.com"},
            instance=setting(),
        )
        self.assertFalse(form.is_valid())
        for field in ("host", "username", "password"):
            self.assertIn(field, form.errors)

    def test_blank_secret_keeps_saved_value(self):
        instance = setting(
            mode=EmailSetting.GMAIL_API,
            from_address="orders@example.com",
            google_client_id="cid",
            google_client_secret="saved-secret",
            google_refresh_token="saved-token",
        )
        form = EmailSettingForm(
            data={
                "mode": EmailSetting.GMAIL_API,
                "from_address": "orders@example.com",
                "google_client_id": "cid",
                "google_client_secret": "",
                "google_refresh_token": "",
                "port": 587,
            },
            instance=instance,
        )
        self.assertTrue(form.is_valid(), form.errors)
        saved = form.save(commit=False)
        self.assertEqual(saved.google_client_secret, "saved-secret")
        self.assertEqual(saved.google_refresh_token, "saved-token")


class EmailContextTests(SimpleTestCase):
    @patch("notifications.outbox.SiteSetting.get_solo")
    def test_context_includes_account_email_and_absolute_login_url(self, mock_get_solo):
        mock_get_solo.return_value = MagicMock(
            site_name="Flame & Grill", currency_symbol="$", opening_hours="11am-10pm"
        )
        order = MagicMock()
        order.email = "guest@example.com"
        order.user_id = None
        context = email_context(order, "https://flame.example.com/orders/ABC/", "")
        self.assertEqual(context["account_email"], "guest@example.com")
        self.assertEqual(context["login_url"], "https://flame.example.com/accounts/login/")
