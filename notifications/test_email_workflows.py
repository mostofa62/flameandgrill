"""Business-workflow and webhook tests.

Workflows use TransactionTestCase so ``transaction.on_commit`` queueing runs
for real (as it does in the dev/prod autocommit request cycle). Webhooks and
health read stable state and use plain TestCase.
"""

import hashlib
import hmac
import json
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from foods.models import Category, Food, Order, SiteSetting
from notifications.models import (
    EmailDelivery,
    EmailSetting,
    EmailTaskLog,
    Notification,
    ProviderConfig,
    ProviderWebhookEvent,
)
from notifications.outbox import queue_order_confirmation, record_message, record_order_confirmation
from notifications.tasks import deliver_notification, dispatch_due_notifications
from notifications.test_email_dispatcher import StubProvider, accepted, configure_provider

User = get_user_model()


def _store_template_without_context_copy(data, sender, template, context, **kwargs):
    data.setdefault("templates", []).append(template)
    data.setdefault("context", []).append(context)


@override_settings(EMAIL_BACKEND="notifications.backends.SiteEmailBackend")
class RegistrationWorkflowTests(TransactionTestCase):
    def setUp(self):
        # Seeded console provider: deterministic approval-free path.
        ProviderConfig.objects.all().update(enabled=False)
        console, _created = ProviderConfig.objects.get_or_create(kind="console")
        console.enabled = True
        console.sender_email = "orders@example.com"
        console.save()

    def test_registration_queues_welcome_delivery(self):
        # Django 4.2's test client copies template contexts during
        # render_to_string inside a request; on newer Pythons that copy
        # crashes (pre-existing with the password-reset templates too).
        # Patch the store function for this call; production is unaffected.
        with patch(
            "django.test.client.store_rendered_templates",
            _store_template_without_context_copy,
        ):
            response = self.client.post(
                reverse("accounts:register"),
                {
                    "full_name": "Rahim Uddin",
                    "email": "rahim@example.com",
                    "phone": "01712345678",
                    "password1": "Str0ng-Password-42",
                    "password2": "Str0ng-Password-42",
                },
            )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(email="rahim@example.com").exists())
        delivery = EmailDelivery.objects.get(recipient="rahim@example.com", category=EmailDelivery.WELCOME)
        self.assertEqual(delivery.business_event_key, f"welcome:{delivery.user_id}")
        self.assertIn("Rahim", delivery.text_body)

    def test_otp_code_records_delivery(self):
        from notifications.outbox import queue_otp_code

        queue_otp_code("otp@example.com", "123456", 5, name="Rahim")
        delivery = EmailDelivery.objects.get(recipient="otp@example.com")
        self.assertEqual(delivery.category, EmailDelivery.PASSWORD_CHANGE_CODE)
        self.assertIn("123456", delivery.text_body)

    def test_password_reset_records_delivery_with_token_url(self):
        user = User.objects.create_user(email="reset@example.com", password="Str0ng-Password-42")
        with patch(
            "django.test.client.store_rendered_templates",
            _store_template_without_context_copy,
        ):
            response = self.client.post(reverse("accounts:password_reset"), {"email": "reset@example.com"})
        self.assertEqual(response.status_code, 302)
        delivery = EmailDelivery.objects.get(recipient="reset@example.com", category=EmailDelivery.PASSWORD_RESET)
        self.assertIn("/password-reset/", delivery.text_body)
        self.assertIsNotNone(delivery.notification_id)
        self.assertEqual(Notification.objects.get(pk=delivery.notification_id).recipient, "reset@example.com")


class OrderConfirmationWorkflowTests(TransactionTestCase):
    def setUp(self):
        ProviderConfig.objects.all().update(enabled=False)
        console, _created = ProviderConfig.objects.get_or_create(kind="console")
        console.enabled = True
        console.sender_email = "orders@example.com"
        console.save()
        category = Category.objects.create(name="Grill")
        food = Food.objects.create(category=category, name="Kebab", price="10.00")
        self.order = Order.objects.create(
            email="guest@example.com",
            phone="01712345678",
            full_name="Guest",
        )
        self.order.items.create(food=food, food_name=food.name, quantity=1, unit_price=food.price)

    def test_order_confirmation_delivery_is_linked_and_deduped(self):
        queue_order_confirmation(self.order)
        delivery = EmailDelivery.objects.get(order=self.order)
        self.assertEqual(delivery.category, EmailDelivery.ORDER_CONFIRMATION)
        self.assertEqual(delivery.business_event_key, f"order_confirmation:{self.order.pk}")
        again = record_order_confirmation(self.order)
        self.assertEqual(again.pk, delivery.notification_id)
        self.assertEqual(EmailDelivery.objects.filter(order=self.order).count(), 1)

    def test_mail_failure_does_not_roll_back_order(self):
        configure_provider("console", enabled=False)
        mailjet = configure_provider("mailjet", daily_quota=100)
        from notifications.email_providers import ProviderResult, TEMPORARY

        results = {"mailjet": ProviderResult(accepted=False, category=TEMPORARY, error_message="down")}
        calls = []

        def fake_get_provider(config, timeout=15):
            return StubProvider(config, results, calls)

        with patch("notifications.dispatcher.get_provider", side_effect=fake_get_provider):
            notification = record_order_confirmation(self.order)
            handled = deliver_notification(notification.pk)

        self.assertFalse(handled)
        self.assertTrue(Order.objects.filter(pk=self.order.pk).exists())
        notification.refresh_from_db()
        self.assertEqual(notification.status, Notification.PENDING)  # retrying, not lost
        delivery = EmailDelivery.objects.get(order=self.order)
        self.assertEqual(delivery.status, EmailDelivery.RETRYING)
        self.assertEqual(delivery.attempts_history.count(), 1)


class WebhookTests(TestCase):
    def setUp(self):
        self.setting = EmailSetting.get_solo()
        self.brevo = configure_provider("brevo", enabled=True, daily_quota=100)
        self.mailjet = configure_provider("mailjet", enabled=True, daily_quota=100)
        self.mailtrap = configure_provider("mailtrap", enabled=True, daily_quota=100)

    def make_delivery(self, provider, message_id, status=EmailDelivery.ACCEPTED):
        return EmailDelivery.objects.create(
            category=EmailDelivery.ORDER_CONFIRMATION,
            recipient="customer@example.com",
            recipients=["customer@example.com"],
            subject="Hi",
            text_body="Body",
            provider=provider,
            provider_message_id=message_id,
            status=status,
            accepted_at=timezone.now(),
        )

    def test_brevo_delivered_event_and_idempotency(self):
        self.brevo.webhook_secret = "brevo-secret"
        self.brevo.save()
        delivery = self.make_delivery(self.brevo, "msg-1")
        payload = {
            "event": "delivered",
            "email": "customer@example.com",
            "message-id": "<msg-1>",
            "ts_event": int(timezone.now().timestamp()),
        }
        url = reverse("email_webhooks:brevo_webhook")
        # Unauthenticated post is rejected when a secret is configured.
        rejected = self.client.post(url, data=json.dumps(payload), content_type="application/json")
        self.assertEqual(rejected.status_code, 401)
        response = self.client.post(
            url,
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer brevo-secret",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["processed"], 1)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, EmailDelivery.DELIVERED)
        self.assertIsNotNone(delivery.delivered_at)
        duplicate = self.client.post(
            url,
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer brevo-secret",
        )
        self.assertEqual(duplicate.json()["duplicates"], 1)
        self.assertEqual(ProviderWebhookEvent.objects.count(), 1)

    def test_brevo_open_does_not_prove_delivery(self):
        self.brevo.webhook_secret = "brevo-secret"
        self.brevo.save()
        delivery = self.make_delivery(self.brevo, "msg-2")
        payload = {
            "event": "opened",
            "email": "customer@example.com",
            "message-id": "msg-2",
            "ts_event": int(timezone.now().timestamp()),
        }
        response = self.client.post(
            reverse("email_webhooks:brevo_webhook"),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer brevo-secret",
        )
        self.assertEqual(response.status_code, 200)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, EmailDelivery.ACCEPTED)

    def test_mailtrap_signature_and_delivery_event(self):
        self.mailtrap.webhook_secret = "mt-signing-secret"
        self.mailtrap.save()
        delivery = self.make_delivery(self.mailtrap, "mt-msg-1")
        payload = {
            "events": [
                {
                    "event": "delivery",
                    "message_id": "mt-msg-1",
                    "email": "customer@example.com",
                    "timestamp": int(timezone.now().timestamp()),
                    "event_id": "evt-1",
                    "sending_stream": "transactional",
                    "sending_domain_name": "example.com",
                    "custom_variables": {"delivery_uuid": str(delivery.delivery_uuid)},
                }
            ]
        }
        body = json.dumps(payload).encode("utf-8")
        signature = hmac.new(b"mt-signing-secret", body, hashlib.sha256).hexdigest()
        response = self.client.post(
            reverse("email_webhooks:mailtrap_webhook"),
            data=body,
            content_type="application/json",
            HTTP_MAILTRAP_SIGNATURE=signature,
        )
        self.assertEqual(response.status_code, 200)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, EmailDelivery.DELIVERED)

    def test_mailtrap_bad_signature_rejected(self):
        self.mailtrap.webhook_secret = "mt-signing-secret"
        self.mailtrap.save()
        response = self.client.post(
            reverse("email_webhooks:mailtrap_webhook"),
            data=b'{"events": []}',
            content_type="application/json",
            HTTP_MAILTRAP_SIGNATURE="0" * 64,
        )
        self.assertEqual(response.status_code, 401)

    def test_mailjet_bounce_matches_custom_id(self):
        self.mailjet.webhook_secret = "mj-webhook-pass"
        self.mailjet.save()
        delivery = self.make_delivery(self.mailjet, "19421777835146490")
        payload = [
            {
                "event": "bounce",
                "time": int(timezone.now().timestamp()),
                "MessageID": 19421777835146490,
                "Message_GUID": "guid-1",
                "email": "customer@example.com",
                "hard_bounce": True,
                "blocked": False,
                "error": "user unknown",
                "CustomID": str(delivery.delivery_uuid),
            }
        ]
        import base64

        basic = "Basic " + base64.b64encode(b"mailjet:mj-webhook-pass").decode()
        response = self.client.post(
            reverse("email_webhooks:mailjet_webhook"),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION=basic,
        )
        self.assertEqual(response.status_code, 200)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, EmailDelivery.BOUNCED)


class AdminSmokeTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser(email="admin@example.com", password="Str0ng-Password-42")
        self.client.force_login(self.admin_user)
        configure_provider("brevo", enabled=True, daily_quota=300)

    def test_provider_admin_never_exposes_credentials(self):
        # Structural check (the changelist template itself cannot render under
        # this venv's Python/Django combo): no credential field in list/search,
        # and the form widgets are write-only (render_value=False).
        from django.contrib.admin.sites import site as admin_site

        from notifications.admin import ProviderConfigAdmin
        from notifications.forms import ProviderConfigForm

        model_admin = ProviderConfigAdmin(ProviderConfig, admin_site)
        exposed = set(model_admin.list_display) | set(model_admin.search_fields)
        for secret_field in ("api_key", "api_secret", "api_token", "smtp_password", "webhook_secret"):
            self.assertNotIn(secret_field, exposed)
        for field_name in ("api_key", "api_secret", "api_token", "smtp_password", "webhook_secret"):
            self.assertFalse(ProviderConfigForm.base_fields[field_name].widget.render_value, field_name)

    def test_delivery_search_tolerates_non_uuid_terms(self):
        from django.contrib.admin.sites import site as admin_site
        from django.test import RequestFactory

        from notifications.admin import EmailDeliveryAdmin

        model_admin = EmailDeliveryAdmin(EmailDelivery, admin_site)
        request = RequestFactory().get("/admin/notifications/emaildelivery/", {"q": "nonsense"})
        queryset, _may_have_duplicates = model_admin.get_search_results(
            request, EmailDelivery.objects.all(), "nonsense"
        )
        self.assertEqual(queryset.count(), 0)
        # A real UUID term keeps the delivery_uuid lookup.
        queryset, _may_have_duplicates = model_admin.get_search_results(
            request, EmailDelivery.objects.all(), str(uuid.uuid4())
        )
        self.assertEqual(queryset.count(), 0)

    def test_test_sender_is_linked_from_admin_lists(self):
        # Regression: the test sender/dashboard pages existed but had no link
        # from any changelist, so they were unreachable by navigation.
        from django.contrib.admin.sites import site as admin_site
        from django.template.loader import get_template

        from notifications.admin import EmailSettingAdmin, ProviderConfigAdmin, test_sender_url

        for template_name in (
            "admin/notifications/emaildelivery/change_list.html",
            "admin/notifications/notification/change_list.html",
        ):
            template = get_template(template_name)
            self.assertIn("notifications_emaildelivery_test_sender", template.template.source)

        provider = ProviderConfig.objects.get(kind="brevo")
        provider_admin = ProviderConfigAdmin(ProviderConfig, admin_site)
        self.assertIn("test_sender_link", provider_admin.list_display)
        self.assertIn("test-sender", str(provider_admin.test_sender_link(provider)))
        self.assertIn(f"provider={provider.pk}", str(provider_admin.test_sender_link(provider)))

        setting_admin = EmailSettingAdmin(EmailSetting, admin_site)
        self.assertIn("test_sender_link", setting_admin.readonly_fields)
        self.assertIn("test-sender", str(setting_admin.test_sender_link(EmailSetting.get_solo())))
        self.assertEqual(test_sender_url(provider), reverse("admin:notifications_emaildelivery_test_sender") + f"?provider={provider.pk}")

    def test_email_dashboard_renders(self):
        with patch(
            "django.test.client.store_rendered_templates",
            _store_template_without_context_copy,
        ):
            response = self.client.get(reverse("admin:notifications_emaildelivery_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Email dashboard")

    def test_test_email_page_renders(self):
        provider = ProviderConfig.objects.get(kind="brevo")
        with patch(
            "django.test.client.store_rendered_templates",
            _store_template_without_context_copy,
        ):
            response = self.client.get(reverse("admin:notifications_providerconfig_test_email", args=[provider.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertIn(f"provider={provider.pk}", response.url)
        with patch(
            "django.test.client.store_rendered_templates",
            _store_template_without_context_copy,
        ):
            response = self.client.get(
                reverse("admin:notifications_emaildelivery_test_sender") + f"?provider={provider.pk}"
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test email sender")
        self.assertContains(response, "Send test email now")

    def test_test_sender_sends_plain_email_through_console(self):
        console = configure_provider("console", enabled=True)
        with patch(
            "django.test.client.store_rendered_templates",
            _store_template_without_context_copy,
        ):
            response = self.client.post(
                reverse("admin:notifications_emaildelivery_test_sender"),
                {
                    "provider": console.pk,
                    "recipient": "tester@example.com",
                    "cc": "",
                    "bcc": "",
                    "subject": "Hello from test sender",
                    "preset": "none",
                    "text_body": "Plain test body",
                    "html_body": "",
                },
            )
        self.assertEqual(response.status_code, 302)
        delivery = EmailDelivery.objects.get(category=EmailDelivery.TEST, recipient="tester@example.com")
        self.assertEqual(delivery.status, EmailDelivery.ACCEPTED)
        self.assertEqual(delivery.provider.kind, "console")
        self.assertEqual(delivery.text_body, "Plain test body")
        self.assertEqual(delivery.html_body, "")

    def test_test_sender_can_test_a_disabled_provider_with_html(self):
        brevo = configure_provider("brevo", enabled=False, daily_quota=100)
        calls = []

        class CapturingProvider:
            kind = "brevo"

            def send(self, message):
                calls.append(message)
                return accepted("brevo-test-1")

        def fake_get_provider(config, timeout=15):
            return CapturingProvider()

        with patch("notifications.admin.get_provider", side_effect=fake_get_provider):
            with patch(
                "django.test.client.store_rendered_templates",
                _store_template_without_context_copy,
            ):
                response = self.client.post(
                    reverse("admin:notifications_emaildelivery_test_sender"),
                    {
                        "provider": brevo.pk,
                        "recipient": "tester@example.com",
                        "cc": "cc@example.com",
                        "bcc": "",
                        "subject": "HTML test",
                        "preset": "none",
                        "text_body": "Text part",
                        "html_body": "<p>HTML part</p>",
                    },
                )
        self.assertEqual(response.status_code, 302)
        delivery = EmailDelivery.objects.get(category=EmailDelivery.TEST, recipient="tester@example.com")
        self.assertEqual(delivery.status, EmailDelivery.ACCEPTED)
        self.assertEqual(delivery.provider_message_id, "brevo-test-1")
        self.assertEqual(delivery.cc_recipients, ["cc@example.com"])
        self.assertEqual(calls[0].html, "<p>HTML part</p>")
        log = EmailTaskLog.objects.filter(task_label="Admin test email").latest("started_at")
        self.assertEqual(log.accepted_count, 1)
        self.assertEqual(log.details[0]["provider"], "brevo")


class CredentialFormTests(TestCase):
    """Secret boxes are write-only (always blank) — these pin keep/replace/clear semantics."""

    def _provider_form_data(self, provider, **overrides):
        data = {
            "kind": provider.kind,
            "integration_type": provider.integration_type,
            "sender_email": "orders@example.com",
            "sender_name": "Flame & Grill",
            "priority": "10",
            "api_key": "",
            "api_secret": "",
            "api_token": "",
            "smtp_host": "",
            "smtp_port": "587",
            "smtp_username": "",
            "smtp_password": "",
            "smtp_timeout": "15",
            "webhook_secret": "",
            "hourly_quota": "",
            "daily_quota": "",
            "monthly_quota": "",
            "safety_margin_percent": "0",
            "hourly_used": "0",
            "daily_used": "0",
            "monthly_used": "0",
            "hourly_reserved": "0",
            "daily_reserved": "0",
            "monthly_reserved": "0",
            "health_status": "unknown",
            "last_error": "",
        }
        data.update(overrides)
        return data

    def test_secret_widgets_never_render_and_block_autofill(self):
        from notifications.forms import EmailSettingForm, ProviderConfigForm

        for field_name in ("api_key", "api_secret", "api_token", "smtp_password", "webhook_secret"):
            widget = ProviderConfigForm.base_fields[field_name].widget
            self.assertFalse(widget.render_value, field_name)
            self.assertEqual(widget.attrs.get("autocomplete"), "new-password", field_name)
        widget = EmailSettingForm.base_fields["password"].widget
        self.assertFalse(widget.render_value)
        self.assertEqual(widget.attrs.get("autocomplete"), "new-password")

    def test_blank_secret_boxes_keep_saved_values(self):
        from notifications.forms import ProviderConfigForm

        provider = configure_provider("mailjet")
        provider.api_key = "saved-key"
        provider.api_secret = "saved-secret"
        provider.save()
        form = ProviderConfigForm(data=self._provider_form_data(provider), instance=provider)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        provider.refresh_from_db()
        self.assertEqual(provider.api_key, "saved-key")
        self.assertEqual(provider.api_secret, "saved-secret")

    def test_typed_secret_replaces_and_clear_box_resets(self):
        from notifications.forms import ProviderConfigForm

        provider = configure_provider("mailjet")
        provider.api_key = "old-key"
        provider.api_secret = "old-secret"
        provider.save()

        form = ProviderConfigForm(
            data=self._provider_form_data(provider, api_key="new-key", clear_api_secret="on"),
            instance=provider,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        provider.refresh_from_db()
        self.assertEqual(provider.api_key, "new-key")
        self.assertEqual(provider.api_secret, "")

        # Clear + typed in the same submit is ambiguous: reject it, change nothing.
        form = ProviderConfigForm(
            data=self._provider_form_data(provider, api_key="another-key", clear_api_key="on"),
            instance=provider,
        )
        self.assertFalse(form.is_valid())
        provider.refresh_from_db()
        self.assertEqual(provider.api_key, "new-key")

    def test_credential_state_shows_saved_environment_and_missing(self):
        from django.contrib.admin.sites import site as admin_site

        from notifications.admin import ProviderConfigAdmin

        model_admin = ProviderConfigAdmin(ProviderConfig, admin_site)
        brevo = configure_provider("brevo")
        brevo.api_key = "saved-brevo-key"
        brevo.save()
        self.assertIn("API key: saved in database", model_admin.credential_state(brevo))
        self.assertEqual(model_admin.credentials_summary(brevo), "1 saved")

        mailtrap = configure_provider("mailtrap")
        mailtrap.api_token = ""
        mailtrap.save()
        with override_settings(MAILTRAP_API_TOKEN="env-token"):
            self.assertIn("API token: environment fallback", model_admin.credential_state(mailtrap))
            self.assertEqual(model_admin.credentials_summary(mailtrap), "1 env")

        mailjet = configure_provider("mailjet")
        mailjet.api_key = "saved"
        mailjet.api_secret = ""
        mailjet.save()
        state = model_admin.credential_state(mailjet)
        self.assertIn("Secret key: not set", state)
        # Values themselves must never leak into the state display.
        self.assertNotIn("saved-brevo-key", model_admin.credential_state(brevo))

    def test_email_setting_password_clear_box(self):
        from notifications.forms import EmailSettingForm

        setting = EmailSetting.get_solo()
        setting.mode = EmailSetting.CONSOLE
        setting.password = "smtp-secret"
        setting.save()
        form = EmailSettingForm(
            data={
                "mode": "console",
                "from_address": "orders@example.com",
                "host": "",
                "port": "587",
                "username": "",
                "password": "",
                "clear_password": "on",
                "use_tls": "on",
                "strategy": "priority",
                "single_provider": "",
                "fallback_enabled": "on",
                "max_provider_attempts": "3",
                "quota_timezone": "Asia/Dhaka",
            },
            instance=setting,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        setting.refresh_from_db()
        self.assertEqual(setting.password, "")


class TaskLogTests(TestCase):
    def setUp(self):
        ProviderConfig.objects.all().update(enabled=False)
        configure_provider("console", enabled=True)

    def test_sweep_run_is_logged_with_due_and_enqueued(self):
        notification = record_message("sweep@example.com", "Subject", "Body")
        count = dispatch_due_notifications()
        self.assertEqual(count, 1)
        log = EmailTaskLog.objects.get(task_label="Notification retry sweep")
        self.assertEqual(log.due_count, 1)
        self.assertEqual(log.enqueued_count, 1)
        self.assertIn(notification.pk, [d.get("notification_id") for d in log.details])
        self.assertIsNotNone(log.finished_at)

    def test_successful_delivery_run_is_logged_with_outcome(self):
        notification = record_message("ok@example.com", "Subject", "Body")
        self.assertTrue(deliver_notification(notification.pk))
        log = EmailTaskLog.objects.filter(task_label="Deliver notification").latest("started_at")
        self.assertEqual(log.status, EmailTaskLog.SUCCESS)
        self.assertEqual(log.accepted_count, 1)
        detail = log.details[0]
        self.assertEqual(detail["result"], "accepted")
        self.assertEqual(detail["provider"], "console")
        self.assertEqual(detail["recipient"], "ok@example.com")

    def test_failed_delivery_run_is_logged_with_category(self):
        configure_provider("console", enabled=False)
        configure_provider("mailjet", enabled=True, daily_quota=100)
        from notifications.email_providers import ProviderResult, TEMPORARY
        from notifications.test_email_dispatcher import StubProvider

        results = {"mailjet": ProviderResult(accepted=False, category=TEMPORARY, error_message="upstream down")}
        calls = []

        def fake_get_provider(config, timeout=15):
            return StubProvider(config, results, calls)

        notification = record_message("fail@example.com", "Subject", "Body")
        with patch("notifications.dispatcher.get_provider", side_effect=fake_get_provider):
            self.assertFalse(deliver_notification(notification.pk))
        log = EmailTaskLog.objects.filter(task_label="Deliver notification").latest("started_at")
        self.assertEqual(log.status, EmailTaskLog.FAILED)
        self.assertEqual(log.failed_count, 1)
        self.assertIn("temporary", log.details[0]["error"])
        notification.refresh_from_db()
        self.assertEqual(notification.status, Notification.PENDING)  # sweep will retry it


class HealthTests(TestCase):
    def test_health_reports_missing_worker_honestly(self):
        from notifications.health import q_cluster_health

        health = q_cluster_health()
        self.assertIsInstance(health["sync_mode"], bool)
        self.assertFalse(health["worker_recently_observed"])
        self.assertIsNone(health["last_task_finished_at"])

    def test_health_uses_last_finished_task(self):
        from django_q.models import Task

        from notifications.health import q_cluster_health

        Task.objects.create(
            id=uuid.uuid4().hex,
            name="notifications.tasks.dispatch_due_notifications",
            func="notifications.tasks.dispatch_due_notifications",
            started=timezone.now(),
            stopped=timezone.now(),
            success=True,
        )
        health = q_cluster_health()
        self.assertTrue(health["worker_recently_observed"])
        self.assertIsNotNone(health["last_sweep_finished_at"])
