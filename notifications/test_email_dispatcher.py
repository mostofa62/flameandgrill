"""Dispatcher, quota and backend tests.

Providers are stubs injected at ``notifications.dispatcher.get_provider``;
nothing leaves the process. Seeded provider rows from migration 0005 exist
in the test DB, so each test configures the rows it needs explicitly.
"""

import threading
from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.mail import EmailMessage, EmailMultiAlternatives, send_mail, send_mass_mail
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from notifications import dispatcher
from notifications.dispatcher import EmailDeliveryError, deliver, ordered_candidates
from notifications.email_providers import (
    PERMANENT_PROVIDER,
    RATE_LIMITED,
    TEMPORARY,
    UNCERTAIN,
    ProviderResult,
)
from notifications.models import (
    EmailDelivery,
    EmailSetting,
    ProviderConfig,
    quota_windows,
)


class StubProvider:
    def __init__(self, config, results, calls):
        self.config = config
        self.kind = config.kind
        self._results = results
        self._calls = calls

    def send(self, message):
        self._calls.append((self.kind, message))
        return self._results[self.kind]


def accepted(message_id="id-1"):
    return ProviderResult(accepted=True, category="accepted", provider_message_id=message_id, http_status=200)


def configure_provider(kind, **overrides):
    # get_or_create (not get): TransactionTestCase truncates the seeded rows between tests.
    provider, _created = ProviderConfig.objects.get_or_create(kind=kind)
    fields = {
        "enabled": True,
        "sender_email": "orders@example.com",
        "sender_name": "Flame & Grill",
        "api_key": "",
        "api_secret": "",
        "api_token": "",
        "health_status": ProviderConfig.HEALTH_UNKNOWN,
        "rate_limited_until": None,
        "hourly_used": 0,
        "daily_used": 0,
        "monthly_used": 0,
        "hourly_reserved": 0,
        "daily_reserved": 0,
        "monthly_reserved": 0,
    }
    if kind == "mailjet":
        fields.update(api_key="mj-key", api_secret="mj-secret", priority=10)
    elif kind == "mailtrap":
        fields.update(api_token="mt-token", priority=20)
    elif kind == "brevo":
        fields.update(api_key="brevo-key", priority=30)
    elif kind == "smtp":
        fields.update(priority=40)
    elif kind == "console":
        fields.update(priority=90)
    fields.update(overrides)
    for key, value in fields.items():
        setattr(provider, key, value)
    provider.save()
    provider.refresh_from_db()
    return provider


def make_delivery(**overrides):
    fields = {
        "category": EmailDelivery.ORDER_CONFIRMATION,
        "recipient": "customer@example.com",
        "recipients": ["customer@example.com"],
        "subject": "Your order",
        "text_body": "Thanks",
        "max_attempts": 3,
    }
    fields.update(overrides)
    return EmailDelivery.objects.create(**fields)


class DispatcherTestCase(TestCase):
    def setUp(self):
        self.setting = EmailSetting.get_solo()
        self.setting.strategy = EmailSetting.PRIORITY
        self.setting.fallback_enabled = True
        self.setting.max_provider_attempts = 3
        self.setting.quota_timezone = "Asia/Dhaka"
        self.setting.save()
        self.mailjet = configure_provider("mailjet", daily_quota=100, monthly_quota=1000)
        self.mailtrap = configure_provider("mailtrap", daily_quota=100, monthly_quota=1000)
        self.brevo = configure_provider("brevo", daily_quota=100, monthly_quota=1000)
        configure_provider("smtp", enabled=False)
        configure_provider("console", enabled=False)
        self.calls = []
        self.results = {}

    def stub(self):
        results = self.results
        calls = self.calls

        def fake_get_provider(config, timeout=15):
            return StubProvider(config, results, calls)

        return patch("notifications.dispatcher.get_provider", side_effect=fake_get_provider)

    def test_priority_fallback_after_temporary_failure(self):
        self.results = {
            "mailjet": ProviderResult(accepted=False, category=TEMPORARY, http_status=503, error_message="upstream down"),
            "mailtrap": accepted("mt-1"),
            "brevo": accepted("br-1"),
        }
        delivery = make_delivery()
        with self.stub():
            outcome = deliver(delivery)
        self.assertTrue(outcome.accepted)
        self.assertEqual(outcome.provider_kind, "mailtrap")
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, EmailDelivery.ACCEPTED)
        self.assertEqual(delivery.provider_message_id, "mt-1")
        attempts = list(delivery.attempts_history.all())
        self.assertEqual([a.provider_kind for a in attempts], ["mailjet", "mailtrap"])
        self.assertTrue(attempts[1].is_fallback)
        self.mailjet.refresh_from_db()
        self.mailtrap.refresh_from_db()
        self.assertEqual(self.mailjet.daily_used, 0)  # released on definitive failure
        self.assertEqual(self.mailjet.daily_reserved, 0)
        self.assertEqual(self.mailtrap.daily_used, 1)  # confirmed on acceptance
        self.assertEqual(self.mailtrap.daily_reserved, 0)

    def test_single_provider_mode_without_fallback(self):
        self.setting.strategy = EmailSetting.SINGLE
        self.setting.single_provider = self.mailjet
        self.setting.fallback_enabled = False
        self.setting.save()
        self.results = {
            "mailjet": ProviderResult(accepted=False, category=TEMPORARY, error_message="down"),
            "mailtrap": accepted("mt-1"),
            "brevo": accepted("br-1"),
        }
        delivery = make_delivery()
        with self.stub():
            outcome = deliver(delivery)
        self.assertFalse(outcome.accepted)
        self.assertEqual([kind for kind, _msg in self.calls], ["mailjet"])
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, EmailDelivery.RETRYING)

    def test_no_fallback_for_permanent_recipient_error(self):
        self.results = {
            "mailjet": ProviderResult(accepted=False, category="permanent_recipient", http_status=400, error_message="invalid recipient"),
            "mailtrap": accepted("mt-1"),
            "brevo": accepted("br-1"),
        }
        delivery = make_delivery()
        with self.stub():
            outcome = deliver(delivery)
        self.assertFalse(outcome.accepted)
        self.assertEqual([kind for kind, _msg in self.calls], ["mailjet"])
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, EmailDelivery.REJECTED)

    def test_no_fallback_after_uncertain_timeout(self):
        self.results = {
            "mailjet": ProviderResult(accepted=False, category=UNCERTAIN, error_message="read timed out"),
            "mailtrap": accepted("mt-1"),
            "brevo": accepted("br-1"),
        }
        delivery = make_delivery()
        with self.stub():
            outcome = deliver(delivery)
        self.assertEqual(outcome.status, EmailDelivery.UNKNOWN)
        self.assertEqual([kind for kind, _msg in self.calls], ["mailjet"])
        self.mailjet.refresh_from_db()
        self.assertEqual(self.mailjet.daily_used, 1)  # conservatively consumed
        self.assertEqual(self.mailjet.daily_reserved, 0)

    def test_fallback_after_provider_auth_failure(self):
        self.results = {
            "mailjet": ProviderResult(accepted=False, category=PERMANENT_PROVIDER, http_status=401, error_message="bad key"),
            "mailtrap": accepted("mt-1"),
            "brevo": accepted("br-1"),
        }
        delivery = make_delivery()
        with self.stub():
            outcome = deliver(delivery)
        self.assertTrue(outcome.accepted)
        self.assertEqual(outcome.provider_kind, "mailtrap")
        self.mailjet.refresh_from_db()
        self.assertEqual(self.mailjet.health_status, ProviderConfig.HEALTH_DOWN)

    def test_rate_limited_provider_is_parked_and_falls_back(self):
        self.results = {
            "mailjet": ProviderResult(accepted=False, category=RATE_LIMITED, http_status=429, error_message="slow down", retry_after_seconds=120),
            "mailtrap": accepted("mt-1"),
            "brevo": accepted("br-1"),
        }
        delivery = make_delivery()
        with self.stub():
            outcome = deliver(delivery)
        self.assertTrue(outcome.accepted)
        self.mailjet.refresh_from_db()
        self.assertEqual(self.mailjet.health_status, ProviderConfig.HEALTH_RATE_LIMITED)
        self.assertIsNotNone(self.mailjet.rate_limited_until)

    def test_quota_exhausted_provider_is_skipped(self):
        hour, day, _month = quota_windows(timezone.now(), "Asia/Dhaka")
        self.mailjet.daily_quota = 1
        self.mailjet.daily_used = 1
        self.mailjet.daily_window_start = day
        self.mailjet.hourly_window_start = hour
        self.mailjet.save()
        self.results = {"mailjet": accepted("mj-1"), "mailtrap": accepted("mt-1"), "brevo": accepted("br-1")}
        delivery = make_delivery()
        with self.stub():
            outcome = deliver(delivery)
        self.assertEqual(outcome.provider_kind, "mailtrap")

    def test_all_providers_down_defers_without_provider_attempt(self):
        for provider in (self.mailjet, self.mailtrap, self.brevo):
            provider.enabled = False
            provider.save()
        self.results = {"mailjet": accepted("mj-1"), "mailtrap": accepted("mt-1"), "brevo": accepted("br-1")}
        delivery = make_delivery(max_attempts=3)
        with self.stub():
            outcome = deliver(delivery)
        self.assertFalse(outcome.accepted)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, EmailDelivery.DEFERRED)
        self.assertEqual(self.calls, [])
        self.assertEqual(delivery.attempts_history.count(), 0)

    def test_round_robin_rotates_first_choice(self):
        self.setting.strategy = EmailSetting.ROUND_ROBIN
        self.setting.save()
        first = ordered_candidates(EmailSetting.get_solo())
        second = ordered_candidates(EmailSetting.get_solo())
        self.assertEqual(first[0].kind, "mailjet")
        self.assertEqual(second[0].kind, "mailtrap")

    def test_least_used_prefers_lowest_ratio(self):
        self.setting.strategy = EmailSetting.LEAST_USED
        self.setting.save()
        hour, day, month = quota_windows(timezone.now(), "Asia/Dhaka")
        self.mailjet.daily_quota = 10
        self.mailjet.daily_used = 9
        self.mailjet.daily_window_start = day
        self.mailjet.monthly_window_start = month
        self.mailjet.hourly_window_start = hour
        self.mailjet.save()
        candidates = ordered_candidates(EmailSetting.get_solo())
        self.assertEqual(candidates[0].kind, "mailtrap")

    def test_disabled_and_invalid_providers_are_never_selected(self):
        self.brevo.api_key = ""
        self.brevo.save()
        self.mailtrap.enabled = False
        self.mailtrap.save()
        kinds = [p.kind for p in ordered_candidates(EmailSetting.get_solo())]
        self.assertEqual(kinds, ["mailjet"])

    def _configure_separate_smtp(self):
        self.setting.mode = EmailSetting.SMTP
        self.setting.from_address = "separate@example.com"
        self.setting.host = "separate-smtp.example.com"
        self.setting.port = 587
        self.setting.username = "separate@example.com"
        self.setting.password = "separate-pass"
        self.setting.use_tls = True
        self.setting.use_ssl = False
        self.setting.save()

    def test_separate_smtp_setting_participates_and_replaces_smtp_row(self):
        configure_provider("smtp", enabled=True, smtp_host="row-smtp.example.com", smtp_password="row-pass")
        self._configure_separate_smtp()
        candidates = ordered_candidates(EmailSetting.get_solo())
        smtp_candidates = [p for p in candidates if p.kind == "smtp"]
        self.assertEqual(len(smtp_candidates), 1)
        self.assertIsNone(smtp_candidates[0].pk)  # the separate setting, not the row
        self.assertEqual(smtp_candidates[0].smtp_host, "separate-smtp.example.com")
        self.assertEqual(smtp_candidates[0].priority, 50)

    def test_separate_smtp_setting_sends_when_api_providers_disabled(self):
        configure_provider("mailjet", enabled=False)
        configure_provider("mailtrap", enabled=False)
        configure_provider("brevo", enabled=False)
        configure_provider("smtp", enabled=False, smtp_host="row-smtp.example.com", smtp_password="row-pass")
        self._configure_separate_smtp()
        self.results = {"smtp": accepted("smtp-1")}
        delivery = make_delivery()
        with self.stub():
            outcome = deliver(delivery)
        self.assertTrue(outcome.accepted)
        self.assertEqual(outcome.provider_kind, "smtp")
        delivery.refresh_from_db()
        self.assertEqual(delivery.attempts_history.first().provider_kind, "smtp")

    def test_quota_reservation_and_release_cycle(self):
        configure_provider("mailjet", daily_quota=1)
        provider = ProviderConfig.objects.get(kind="mailjet")
        self.assertTrue(ProviderConfig.reserve_quota(provider.pk, "Asia/Dhaka"))
        self.assertFalse(ProviderConfig.reserve_quota(provider.pk, "Asia/Dhaka"))
        ProviderConfig.release_quota(provider.pk, "Asia/Dhaka")
        self.assertTrue(ProviderConfig.reserve_quota(provider.pk, "Asia/Dhaka"))
        ProviderConfig.confirm_quota(provider.pk, "Asia/Dhaka")
        provider.refresh_from_db()
        self.assertEqual(provider.daily_used, 1)
        self.assertEqual(provider.daily_reserved, 0)
        self.assertFalse(ProviderConfig.reserve_quota(provider.pk, "Asia/Dhaka"))

    def test_quota_windows_reset_in_configured_timezone(self):
        configure_provider("mailjet", daily_quota=5)
        provider = ProviderConfig.objects.get(kind="mailjet")
        hour, day, month = quota_windows(timezone.now(), "Asia/Dhaka")
        provider.daily_used = 5
        provider.daily_window_start = day - timedelta(days=1)
        provider.monthly_used = 4
        provider.monthly_window_start = month
        provider.hourly_window_start = hour
        provider.save()
        # Yesterday's daily usage does not count today (Asia/Dhaka), so a slot frees up.
        self.assertTrue(ProviderConfig.reserve_quota(provider.pk, "Asia/Dhaka"))
        provider.refresh_from_db()
        self.assertEqual(provider.daily_window_start, day)


class ConcurrentQuotaTests(TransactionTestCase):
    def test_concurrent_reservations_never_exceed_quota(self):
        configure_provider("mailjet", daily_quota=3)
        provider = ProviderConfig.objects.get(kind="mailjet")
        results = []

        def worker():
            try:
                results.append(ProviderConfig.reserve_quota(provider.pk, "Asia/Dhaka"))
            except Exception:
                results.append(False)

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(1 for ok in results if ok), 3)


@override_settings(EMAIL_BACKEND="notifications.backends.SiteEmailBackend")
class BackendCompatibilityTests(TestCase):
    def setUp(self):
        self.setting = EmailSetting.get_solo()
        self.setting.strategy = EmailSetting.PRIORITY
        self.setting.fallback_enabled = True
        self.setting.save()
        self.mailjet = configure_provider("mailjet", daily_quota=100)
        configure_provider("mailtrap", enabled=False)
        configure_provider("brevo", enabled=False)
        configure_provider("smtp", enabled=False)
        configure_provider("console", enabled=False)
        self.calls = []
        self.results = {"mailjet": accepted("mj-1")}

    def stub(self):
        results, calls = self.results, self.calls

        def fake_get_provider(config, timeout=15):
            return StubProvider(config, results, calls)

        return patch("notifications.dispatcher.get_provider", side_effect=fake_get_provider)

    def test_send_mail_records_delivery(self):
        with self.stub():
            sent = send_mail("Subject", "Body", "from@example.com", ["to@example.com"])
        self.assertEqual(sent, 1)
        delivery = EmailDelivery.objects.get(recipient="to@example.com")
        self.assertEqual(delivery.status, EmailDelivery.ACCEPTED)
        self.assertEqual(delivery.provider_message_id, "mj-1")

    def test_send_mass_mail(self):
        with self.stub():
            sent = send_mass_mail(
                [
                    ("One", "Body", "from@example.com", ["one@example.com"]),
                    ("Two", "Body", "from@example.com", ["two@example.com"]),
                ]
            )
        self.assertEqual(sent, 2)
        self.assertEqual(EmailDelivery.objects.count(), 2)

    def test_html_alternative_cc_bcc_reply_to_and_attachment(self):
        message = EmailMultiAlternatives(
            subject="Rich",
            body="Text",
            from_email="from@example.com",
            to=["to@example.com"],
            cc=["cc@example.com"],
            bcc=["bcc@example.com"],
            reply_to=["reply@example.com"],
            headers={"X-Custom": "yes"},
        )
        message.attach_alternative("<p>Rich</p>", "text/html")
        message.attach("note.txt", b"attached-bytes", "text/plain")
        with self.stub():
            sent = message.send()
        self.assertEqual(sent, 1)
        _kind, captured = self.calls[0]
        self.assertEqual(captured.html, "<p>Rich</p>")
        self.assertEqual(captured.cc, ["cc@example.com"])
        self.assertEqual(captured.bcc, ["bcc@example.com"])
        self.assertEqual(captured.reply_to, ["reply@example.com"])
        self.assertEqual(captured.headers.get("X-Custom"), "yes")
        self.assertEqual(captured.attachments[0]["content"], b"attached-bytes")

    def test_failure_raises_after_recording_when_not_silent(self):
        self.results = {"mailjet": ProviderResult(accepted=False, category=TEMPORARY, error_message="down")}
        with self.stub():
            with self.assertRaises(EmailDeliveryError):
                send_mail("Subject", "Body", "from@example.com", ["to@example.com"], fail_silently=False)
        delivery = EmailDelivery.objects.get(recipient="to@example.com")
        self.assertEqual(delivery.status, EmailDelivery.RETRYING)

    def test_silent_failure_returns_zero(self):
        self.results = {"mailjet": ProviderResult(accepted=False, category=TEMPORARY, error_message="down")}
        with self.stub():
            sent = EmailMessage("S", "B", "from@example.com", ["to@example.com"]).send(fail_silently=True)
        self.assertEqual(sent, 0)
