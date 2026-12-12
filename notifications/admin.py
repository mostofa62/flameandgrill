import logging
import uuid
from datetime import timedelta

from django import forms
from django.contrib import admin
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from solo.admin import SingletonModelAdmin

from .dispatcher import normalized_message
from .email_providers import get_provider, sanitize_error
from .forms import EmailSettingForm, EmailTestForm, ProviderConfigForm
from .health import q_cluster_health
from .models import (
    EmailDelivery,
    EmailDeliveryAttempt,
    EmailSetting,
    EmailTaskLog,
    Notification,
    ProviderConfig,
    ProviderWebhookEvent,
)
from .task_logs import record_log

logger = logging.getLogger(__name__)


def test_sender_url(provider=None):
    url = reverse("admin:notifications_emaildelivery_test_sender")
    if provider is not None and getattr(provider, "pk", None):
        url = f"{url}?provider={provider.pk}"
    return url


# Credential fields relevant per provider kind: (label, model field, effective-value property).
_CREDENTIAL_FIELDS = {
    ProviderConfig.MAILJET: [
        ("API key", "api_key", "effective_api_key"),
        ("Secret key", "api_secret", "effective_api_secret"),
    ],
    ProviderConfig.MAILTRAP: [("API token", "api_token", "effective_api_token")],
    ProviderConfig.BREVO: [("API key", "api_key", "effective_api_key")],
    ProviderConfig.GMAIL: [
        ("Client ID", "api_key", "effective_api_key"),
        ("Client secret", "api_secret", "effective_api_secret"),
        ("Refresh token", "api_token", "effective_api_token"),
    ],
    ProviderConfig.SMTP: [("SMTP password", "smtp_password", "effective_smtp_password")],
    ProviderConfig.CONSOLE: [],
}


def _credential_states(provider):
    """[(label, 'saved' | 'environment' | 'not set')] — presence only, never values."""
    states = []
    for label, field_name, effective_name in _CREDENTIAL_FIELDS.get(provider.kind, []):
        if getattr(provider, field_name, ""):
            states.append((label, "saved in database"))
        elif getattr(provider, effective_name, ""):
            states.append((label, "environment fallback"))
        else:
            states.append((label, "not set"))
    if provider.kind != ProviderConfig.CONSOLE:
        states.append(("Webhook secret", "saved in database" if provider.webhook_secret else "not set"))
    return states


def _short(value, length=24):
    text = str(value or "")
    return text if len(text) <= length else text[: length - 1] + "…"


class TestEmailForm(forms.Form):
    recipient = forms.EmailField(help_text="A test email is sent to this address through this provider only.")


DEFAULT_TEST_TEXT = (
    "Hello from the Flame & Grill test sender.\n\n"
    "If you can read this plain-text email, the provider accepted and delivered it.\n"
)
DEFAULT_TEST_HTML = (
    "<p>Hello from the <strong>Flame &amp; Grill</strong> test sender.</p>"
    "<p>If you can read this <em>HTML</em> email, the HTML part works too.</p>"
)


def send_test_via_provider(provider, delivery):
    """Submit one prepared test delivery through exactly this provider.

    Bypasses strategy/selection (that is the point of a pre-flight test —
    a disabled provider can be exercised before enabling it), counts
    against the provider's internal quota, and records the attempt.
    """
    from .email_providers import TEMPORARY, ProviderResult

    tz_name = EmailSetting.get_solo().quota_timezone or "Asia/Dhaka"
    if not ProviderConfig.reserve_quota(provider.pk, tz_name):
        delivery.status = EmailDelivery.DEFERRED
        delivery.error_category = "quota"
        delivery.last_error = "Provider quota exhausted."
        delivery.provider = provider
        delivery.integration_type = provider.integration_type
        delivery.save(update_fields=["status", "error_category", "last_error", "provider", "integration_type", "updated_at"])
        EmailDeliveryAttempt.objects.create(
            delivery=delivery, provider=provider, provider_kind=provider.kind, attempt_number=1,
            finished_at=timezone.now(), result=EmailDeliveryAttempt.QUOTA, error_category="quota",
            error_detail="Quota exhausted before test send.",
        )
        record_log(
            "Admin test email", "notifications.admin.send_test_via_provider",
            status=EmailTaskLog.FAILED, due=1, deferred=1,
            details=[{"delivery_uuid": str(delivery.delivery_uuid), "provider": provider.kind, "result": "quota_exhausted"}],
        )
        return delivery
    started = timezone.now()
    try:
        result = get_provider(provider).send(normalized_message(delivery))
    except Exception as exc:  # pragma: no cover - adapters normalize their own errors
        result = ProviderResult(accepted=False, category=TEMPORARY, error_message=sanitize_error(str(exc), provider.secret_values))
    if result.accepted:
        ProviderConfig.confirm_quota(provider.pk, tz_name)
        delivery.status = EmailDelivery.ACCEPTED
        delivery.provider_message_id = result.provider_message_id or ""
        delivery.accepted_at = timezone.now()
    else:
        ProviderConfig.release_quota(provider.pk, tz_name)
        delivery.status = EmailDelivery.FAILED
        delivery.error_category = result.category or ""
        delivery.last_error = sanitize_error(result.error_message or "", provider.secret_values)
        delivery.failed_at = timezone.now()
    delivery.provider = provider
    delivery.integration_type = provider.integration_type
    delivery.save(update_fields=[
        "status", "provider", "integration_type", "provider_message_id", "accepted_at",
        "error_category", "last_error", "failed_at", "updated_at",
    ])
    EmailDeliveryAttempt.objects.create(
        delivery=delivery, provider=provider, provider_kind=provider.kind, attempt_number=1,
        started_at=started, finished_at=timezone.now(), http_status=result.http_status,
        provider_message_id=result.provider_message_id or "",
        result=EmailDeliveryAttempt.ACCEPTED if result.accepted else EmailDeliveryAttempt.TEMPORARY,
        error_category=result.category or "", error_detail=sanitize_error(result.error_message or "", provider.secret_values),
    )
    record_log(
        "Admin test email", "notifications.admin.send_test_via_provider",
        status=EmailTaskLog.SUCCESS if result.accepted else EmailTaskLog.FAILED,
        due=1, accepted=1 if result.accepted else 0, failed=0 if result.accepted else 1,
        details=[{
            "delivery_uuid": str(delivery.delivery_uuid), "provider": provider.kind,
            "recipient": delivery.recipient, "result": delivery.status,
            "provider_message_id": result.provider_message_id or "",
            "error": sanitize_error(result.error_message or ""),
        }],
        error=result.error_message or "",
    )
    return delivery


@admin.register(EmailSetting)
class EmailSettingAdmin(SingletonModelAdmin):
    """The one place mail routing is configured: strategy first, legacy SMTP as fallback."""

    form = EmailSettingForm
    readonly_fields = ("password_state", "round_robin_counter", "test_sender_link")
    fieldsets = (
        (
            "Delivery strategy (multi-provider)",
            {
                "fields": (
                    "strategy",
                    "single_provider",
                    "fallback_enabled",
                    "allow_uncertain_fallback",
                    "max_provider_attempts",
                    "quota_timezone",
                    "round_robin_counter",
                    "test_sender_link",
                ),
                "description": (
                    "REST API providers (Mailjet/Mailtrap/Brevo/Gmail) are the default path on Render Free, "
                    "where outbound SMTP ports 25/465/587 are blocked. Configure providers under "
                    "Email providers; this row only decides how they are chosen."
                ),
            },
        ),
        (
            "Delivery",
            {
                "fields": ("mode",),
                "description": (
                    "Separate SMTP setting: 'Actual' with the complete server fields below is a "
                    "first-class transport used alongside API providers (and replaces the SMTP "
                    "provider row). Note Render Free blocks SMTP ports 25/465/587 — prefer an "
                    "HTTPS API provider there."
                ),
            },
        ),
        ("Sender", {"fields": ("from_address",)}),
        (
            "SMTP server (separate setting)",
            {
                "fields": (
                    "host",
                    "port",
                    "username",
                    "password",
                    "clear_password",
                    "password_state",
                    "use_tls",
                    "use_ssl",
                )
            },
        ),
    )

    @admin.display(description="Password in the database")
    def password_state(self, obj):
        return "Saved" if obj.password_is_set else "Not saved yet"

    @admin.display(description="Test email sender")
    def test_sender_link(self, obj):
        return format_html(
            '<a href="{}">Compose &amp; send a test email</a>',
            test_sender_url(),
        )


@admin.register(ProviderConfig)
class ProviderConfigAdmin(admin.ModelAdmin):
    """Provider rows: credentials are write-only and never appear in list views."""

    form = ProviderConfigForm
    list_display = (
        "kind",
        "enabled",
        "sender_email",
        "priority",
        "health_status",
        "config_valid",
        "credentials_summary",
        "daily_remaining_display",
        "last_success_at",
        "last_checked_at",
        "test_sender_link",
    )
    list_filter = ("kind", "enabled", "health_status", "config_valid", "integration_type")
    search_fields = ("sender_email", "kind")
    readonly_fields = (
        "integration_type",
        "config_valid",
        "health_status",
        "last_error",
        "last_success_at",
        "last_checked_at",
        "rate_limited_until",
        "hourly_window_start",
        "daily_window_start",
        "monthly_window_start",
        "created_at",
        "updated_at",
        "quota_summary",
        "credential_state",
    )
    actions = ("enable_providers", "disable_providers", "validate_providers", "test_providers")
    fieldsets = (
        ("Provider", {"fields": ("kind", "integration_type", "enabled", "priority")}),
        ("Sender", {"fields": ("sender_email", "sender_name")}),
        (
            "API credentials (write-only)",
            {
                "fields": (
                    "credential_state",
                    "api_key",
                    "clear_api_key",
                    "api_secret",
                    "clear_api_secret",
                    "api_token",
                    "clear_api_token",
                ),
                "description": "Value boxes are always blank by design (saved secrets are never shown). The Credential state line shows what is saved; type only to replace, or tick a Clear box to remove a saved value.",
            },
        ),
        (
            "SMTP (only for the SMTP provider)",
            {"fields": ("smtp_host", "smtp_port", "smtp_username", "smtp_password", "clear_smtp_password", "smtp_use_tls", "smtp_use_ssl", "smtp_timeout")},
        ),
        ("Webhook", {"fields": ("webhook_secret", "clear_webhook_secret")}),
        (
            "Internal quotas (set from your real provider account)",
            {"fields": ("hourly_quota", "daily_quota", "monthly_quota", "safety_margin_percent", "quota_summary")},
        ),
        (
            "Usage counters (manual adjustment)",
            {
                "fields": (
                    "hourly_used",
                    "daily_used",
                    "monthly_used",
                    "hourly_reserved",
                    "daily_reserved",
                    "monthly_reserved",
                    "hourly_window_start",
                    "daily_window_start",
                    "monthly_window_start",
                )
            },
        ),
        (
            "Health",
            {"fields": ("health_status", "config_valid", "last_error", "last_success_at", "last_checked_at", "rate_limited_until", "created_at", "updated_at")},
        ),
    )

    @admin.display(description="Credential state (values never shown)")
    def credential_state(self, obj):
        states = _credential_states(obj)
        if not states:
            return "No credentials needed."
        return "; ".join(f"{label}: {state}" for label, state in states)

    @admin.display(description="Credentials")
    def credentials_summary(self, obj):
        states = _credential_states(obj)
        # The webhook secret is optional everywhere; count only provider credentials here.
        states = [(label, state) for label, state in states if label != "Webhook secret"]
        if not states:
            return "—"
        saved = sum(1 for _label, state in states if state == "saved in database")
        env = sum(1 for _label, state in states if state == "environment fallback")
        missing = sum(1 for _label, state in states if state == "not set")
        parts = []
        if saved:
            parts.append(f"{saved} saved")
        if env:
            parts.append(f"{env} env")
        if missing:
            parts.append(f"{missing} missing")
        return " · ".join(parts)

    @admin.display(description="Test email")
    def test_sender_link(self, obj):
        return format_html('<a href="{}">Send test</a>', test_sender_url(obj))

    @admin.display(description="Daily quota left")
    def daily_remaining_display(self, obj):
        remaining = obj.remaining()
        daily = remaining.get("daily")
        return "unlimited" if daily is None else str(daily)

    @admin.display(description="Quota usage")
    def quota_summary(self, obj):
        remaining = obj.remaining()
        parts = []
        for name in ("hourly", "daily", "monthly"):
            value = remaining.get(name)
            parts.append(f"{name}: {'unlimited' if value is None else value} left")
        return "; ".join(parts)

    @admin.action(description="Enable selected providers")
    def enable_providers(self, request, queryset):
        queryset.update(enabled=True)
        self.message_user(request, f"{queryset.count()} provider(s) enabled.")

    @admin.action(description="Disable selected providers")
    def disable_providers(self, request, queryset):
        queryset.update(enabled=False)
        self.message_user(request, f"{queryset.count()} provider(s) disabled.")

    @admin.action(description="Validate configuration (no network)")
    def validate_providers(self, request, queryset):
        for provider in queryset:
            valid, message = provider.validate_configuration()
            ProviderConfig.objects.filter(pk=provider.pk).update(
                config_valid=valid, last_checked_at=timezone.now(), last_error="" if valid else message
            )
            self.message_user(request, f"{provider.kind}: {'OK' if valid else message}", level="success" if valid else "warning")

    @admin.action(description="Test provider connection")
    def test_providers(self, request, queryset):
        for provider in queryset:
            try:
                ok, message = get_provider(provider).test_connection()
            except Exception as exc:  # never surface a secret-bearing exception verbatim
                ok, message = False, sanitize_error(str(exc), provider.secret_values)
            ProviderConfig.objects.filter(pk=provider.pk).update(
                config_valid=ok,
                health_status=ProviderConfig.HEALTH_HEALTHY if ok else ProviderConfig.HEALTH_DOWN,
                last_checked_at=timezone.now(),
                last_error="" if ok else message,
                last_success_at=timezone.now() if ok else provider.last_success_at,
            )
            self.message_user(request, f"{provider.kind}: {message}", level="success" if ok else "error")

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                "<int:provider_id>/test-email/",
                self.admin_site.admin_view(self.test_email_view),
                name="notifications_providerconfig_test_email",
            )
        ]
        return custom + urls

    def test_email_view(self, request, provider_id):
        """Per-provider test shortcut → the unified compose-and-test sender."""
        provider = get_object_or_404(ProviderConfig, pk=provider_id)
        return redirect(test_sender_url(provider))

    def _send_test(self, provider, delivery):
        return send_test_via_provider(provider, delivery)

class EmailDeliveryAttemptInline(admin.TabularInline):
    model = EmailDeliveryAttempt
    extra = 0
    can_delete = False
    show_change_link = False
    readonly_fields = (
        "provider_kind", "attempt_number", "started_at", "finished_at", "http_status",
        "provider_message_id", "result", "error_category", "error_detail", "is_fallback",
    )


@admin.register(EmailDelivery)
class EmailDeliveryAdmin(admin.ModelAdmin):
    """Delivery history: provider acceptance is shown separately from delivery."""

    list_display = (
        "delivery_uuid_short",
        "category",
        "recipient",
        "subject_short",
        "provider_kind_display",
        "status",
        "attempts_display",
        "provider_message_id_short",
        "created_at",
    )
    list_filter = ("status", "category", "provider__kind", "created_at")
    search_fields = ("recipient", "subject", "provider_message_id", "delivery_uuid")
    date_hierarchy = "created_at"
    inlines = (EmailDeliveryAttemptInline,)
    actions = ("retry_deliveries", "retry_unknown_deliveries")
    readonly_fields = (
        "delivery_uuid", "category", "recipient", "recipients", "cc_recipients", "bcc_recipients",
        "reply_to_recipients", "from_email", "subject", "text_body", "html_body", "headers",
        "provider", "integration_type", "status", "provider_message_id", "business_event_key",
        "idempotency_key", "notification", "order", "user", "attempts", "max_attempts",
        "last_error", "error_category", "next_attempt_at", "processing_started_at",
        "accepted_at", "delivered_at", "failed_at", "created_at", "updated_at",
    )

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path("dashboard/", self.admin_site.admin_view(self.dashboard_view), name="notifications_emaildelivery_dashboard"),
            path("test-sender/", self.admin_site.admin_view(self.test_sender_view), name="notifications_emaildelivery_test_sender"),
        ]
        return custom + urls

    def test_sender_view(self, request):
        """Compose-and-test sender: pick any provider, write plain/HTML mail, send it now."""
        result_delivery = None
        sent_id = request.GET.get("sent")
        if sent_id:
            result_delivery = EmailDelivery.objects.filter(pk=sent_id).select_related("provider").first()
        if request.method == "POST":
            form = EmailTestForm(request.POST)
            if form.is_valid():
                provider = form.cleaned_data["provider"]
                recipient = form.cleaned_data["recipient"]
                text_body = (form.cleaned_data.get("text_body") or "").strip()
                html_body = (form.cleaned_data.get("html_body") or "").strip()
                preset = form.cleaned_data.get("preset") or "none"
                if preset == "plain" and not text_body:
                    text_body = DEFAULT_TEST_TEXT
                if preset == "html":
                    if not html_body:
                        html_body = DEFAULT_TEST_HTML
                    if not text_body:
                        text_body = DEFAULT_TEST_TEXT
                subject = form.cleaned_data["subject"] or "Test email from Flame & Grill admin"
                delivery = EmailDelivery.objects.create(
                    category=EmailDelivery.TEST,
                    recipient=recipient,
                    recipients=[recipient],
                    cc_recipients=form.cleaned_data.get("cc") or [],
                    bcc_recipients=form.cleaned_data.get("bcc") or [],
                    from_email=provider.sender_email or "",
                    subject=subject,
                    text_body=text_body,
                    html_body=html_body,
                    provider=provider,
                    integration_type=provider.integration_type,
                    max_attempts=1,
                )
                send_test_via_provider(provider, delivery)
                delivery.refresh_from_db()
                test_note = ""
                if not provider.enabled:
                    test_note = " (provider is disabled — sent directly for this test only)"
                self.message_user(
                    request,
                    f"Test email via {provider.get_kind_display()} to {recipient}: "
                    f"{delivery.get_status_display()}{test_note}.",
                    level="success" if delivery.status == EmailDelivery.ACCEPTED else "error",
                )
                return redirect(f"/admin/notifications/emaildelivery/test-sender/?sent={delivery.pk}&provider={provider.pk}")
        else:
            initial = {
                "recipient": request.user.email,
                "subject": "Test email from Flame & Grill admin",
                "text_body": DEFAULT_TEST_TEXT,
                "html_body": "",
                "preset": "plain",
            }
            provider_id = request.GET.get("provider")
            if provider_id:
                initial["provider"] = provider_id
            else:
                first_enabled = (
                    ProviderConfig.objects.filter(enabled=True).order_by("priority", "kind").first()
                    or ProviderConfig.objects.order_by("priority", "kind").first()
                )
                if first_enabled:
                    initial["provider"] = first_enabled.pk
            form = EmailTestForm(initial=initial)
        context = {
            **self.admin_site.each_context(request),
            "title": "Test email sender",
            "form": form,
            "result_delivery": result_delivery,
            "recent_tests": list(
                EmailDelivery.objects.filter(category=EmailDelivery.TEST).select_related("provider").order_by("-created_at")[:10]
            ),
            "providers": list(ProviderConfig.objects.order_by("priority", "kind")),
            "default_test_text": DEFAULT_TEST_TEXT,
            "default_test_html": DEFAULT_TEST_HTML,
        }
        return TemplateResponse(request, "admin/notifications/test_sender.html", context)

    def get_search_results(self, request, queryset, search_term):
        # A non-UUID search term against delivery_uuid would 500; only add
        # the UUID lookup when the term actually parses as one.
        try:
            uuid.UUID(search_term.strip())
            return super().get_search_results(request, queryset, search_term)
        except (ValueError, AttributeError):
            original = self.search_fields
            self.search_fields = tuple(f for f in original if f != "delivery_uuid")
            try:
                return super().get_search_results(request, queryset, search_term)
            finally:
                self.search_fields = original

    @admin.display(description="Delivery UUID")
    def delivery_uuid_short(self, obj):
        return _short(str(obj.delivery_uuid), 18)

    @admin.display(description="Subject")
    def subject_short(self, obj):
        return _short(obj.subject, 40)

    @admin.display(description="Provider")
    def provider_kind_display(self, obj):
        if obj.provider_id:
            return obj.provider.get_kind_display()
        attempts = obj.attempts_history.first()
        return attempts.provider_kind if attempts else "—"

    @admin.display(description="Tries")
    def attempts_display(self, obj):
        return f"{obj.attempts}/{obj.max_attempts}"

    @admin.display(description="Provider message ID")
    def provider_message_id_short(self, obj):
        return _short(obj.provider_message_id, 24)

    @admin.action(description="Retry selected eligible deliveries")
    def retry_deliveries(self, request, queryset):
        eligible = queryset.filter(
            status__in=[
                EmailDelivery.FAILED, EmailDelivery.RETRYING,
                EmailDelivery.DEFERRED, EmailDelivery.PENDING,
            ]
        )
        count = 0
        for delivery in eligible:
            delivery.status = EmailDelivery.PENDING
            delivery.attempts = 0
            delivery.last_error = ""
            delivery.error_category = ""
            delivery.failed_at = None
            delivery.next_attempt_at = timezone.now()
            delivery.save(update_fields=["status", "attempts", "last_error", "error_category", "failed_at", "next_attempt_at", "updated_at"])
            if delivery.notification_id:
                Notification.objects.filter(pk=delivery.notification_id).update(
                    status=Notification.PENDING, attempts=0, last_error="", next_attempt_at=timezone.now(), updated_at=timezone.now()
                )
            count += 1
        skipped = queryset.exclude(pk__in=list(eligible.values_list("pk", flat=True))).count()
        self.message_user(
            request,
            f"{count} deliverie(s) re-queued." + (f" {skipped} skipped (accepted/delivered/bounced/rejected/unknown are never auto-retried)." if skipped else ""),
        )

    @admin.action(description="Retry UNKNOWN deliveries (may duplicate — inspect first)")
    def retry_unknown_deliveries(self, request, queryset):
        count = 0
        for delivery in queryset.filter(status=EmailDelivery.UNKNOWN):
            delivery.status = EmailDelivery.PENDING
            delivery.attempts = 0
            delivery.next_attempt_at = timezone.now()
            delivery.save(update_fields=["status", "attempts", "next_attempt_at", "updated_at"])
            if delivery.notification_id:
                Notification.objects.filter(pk=delivery.notification_id).update(
                    status=Notification.PENDING, attempts=0, next_attempt_at=timezone.now(), updated_at=timezone.now()
                )
            count += 1
        self.message_user(request, f"{count} unknown deliverie(s) re-queued for manual retry.")

    def dashboard_view(self, request):
        now = timezone.now()
        today_counts = (
            EmailDelivery.objects.filter(created_at__gte=now - timedelta(days=1))
            .values("status")
            .annotate(total=Count("id"))
        )
        context = {
            **self.admin_site.each_context(request),
            "title": "Email dashboard",
            "health": q_cluster_health(),
            "today_counts": {row["status"]: row["total"] for row in today_counts},
            "providers": list(ProviderConfig.objects.all()),
            "recent_errors": list(
                EmailDelivery.objects.filter(status__in=[EmailDelivery.FAILED, EmailDelivery.UNKNOWN, EmailDelivery.BOUNCED, EmailDelivery.REJECTED])
                .order_by("-created_at")[:10]
            ),
            "webhook_events_24h": ProviderWebhookEvent.objects.filter(received_at__gte=now - timedelta(hours=24)).count(),
            "setting": EmailSetting.get_solo(),
            "task_logs": list(EmailTaskLog.objects.all()[:15]),
        }
        return TemplateResponse(request, "admin/notifications/email_dashboard.html", context)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    """The ledger of what the site owes its customers: sent, waiting, or given up - and why."""

    list_display = (
        "recipient",
        "channel",
        "order",
        "status",
        "tries",
        "delivery_info",
        "next_attempt_at",
        "sent_at",
        "created_at",
    )
    list_filter = ("channel", "status", "created_at")
    search_fields = ("recipient", "subject", "order__reference")
    date_hierarchy = "created_at"
    readonly_fields = ("attempts", "last_error", "sent_at", "created_at", "updated_at")
    actions = ("resend",)

    @admin.display(description="Tries")
    def tries(self, obj):
        return f"{obj.attempts}/{obj.max_attempts}"

    @admin.display(description="Delivery / provider")
    def delivery_info(self, obj):
        delivery = getattr(obj, "email_delivery", None)
        if delivery is None:
            return "—"
        kind = delivery.provider.kind if delivery.provider_id else "?"
        return f"{delivery.get_status_display()} via {kind}"

    @admin.action(description="Put these back in the queue with a fresh set of attempts")
    def resend(self, request, queryset):
        # Making the rows due is enough - the scheduled sweep finds them within the next
        # interval, so this does not depend on reaching the queue from the admin's process.
        # The linked delivery is reset too, unless it was already accepted/delivered
        # (the dispatcher would refuse to re-send those anyway).
        queued = queryset.update(
            status=Notification.PENDING,
            attempts=0,
            last_error="",
            next_attempt_at=timezone.now(),
        )
        for notification in queryset:
            delivery = getattr(notification, "email_delivery", None)
            if delivery is not None and delivery.status not in (
                EmailDelivery.ACCEPTED, EmailDelivery.DELIVERED,
            ):
                EmailDelivery.objects.filter(pk=delivery.pk).update(
                    status=EmailDelivery.PENDING, attempts=0, last_error="", next_attempt_at=timezone.now(), updated_at=timezone.now()
                )
        self.message_user(request, f"{queued} message(s) queued for the next sweep.")


@admin.register(EmailTaskLog)
class EmailTaskLogAdmin(admin.ModelAdmin):
    """What each sweep/task run actually did — counts plus per-item outcomes."""

    list_display = (
        "started_at",
        "task_label",
        "status",
        "counts_display",
        "duration_ms",
        "finished_at",
    )
    list_filter = ("task_label", "status", "started_at")
    search_fields = ("task_label", "func", "error")
    date_hierarchy = "started_at"
    readonly_fields = (
        "task_label", "func", "status", "started_at", "finished_at", "duration_ms",
        "due_count", "enqueued_count", "accepted_count", "failed_count",
        "deferred_count", "unknown_count", "skipped_count", "details", "error", "created_at",
    )
    actions = None

    @admin.display(description="Due / enqueued / accepted / failed")
    def counts_display(self, obj):
        return f"{obj.due_count} / {obj.enqueued_count} / {obj.accepted_count} / {obj.failed_count}"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser
