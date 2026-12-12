import os
import time
import uuid
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import OperationalError, models, transaction
from django.utils import timezone
from solo.models import SingletonModel


def quota_windows(now=None, tz_name="Asia/Dhaka"):
    """Return (hour_start_datetime, day_date, month_date) in the quota timezone."""
    try:
        tz = ZoneInfo(tz_name or "Asia/Dhaka")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    local = (now or timezone.now()).astimezone(tz)
    hour_start = local.replace(minute=0, second=0, microsecond=0)
    return hour_start, local.date(), local.date().replace(day=1)


def _env_value(setting_name, env_name):
    value = getattr(settings, setting_name, "") or os.environ.get(env_name, "")
    return value or ""


class EmailSetting(SingletonModel):
    """One-row mail configuration edited from the admin: where order emails go and how they leave.

    Extended (not replaced) for the multi-provider system: ``mode``/SMTP fields
    remain the legacy fallback used when no provider rows exist, while the
    strategy fields below decide how enabled ``ProviderConfig`` rows are used.
    """

    CONSOLE = "console"
    SMTP = "smtp"
    MODE_CHOICES = [
        (CONSOLE, "Console (write to the server log, never really send)"),
        (SMTP, "Actual (send through an SMTP server)"),
    ]

    SINGLE = "single"
    PRIORITY = "priority"
    QUOTA_AWARE = "quota_aware"
    ROUND_ROBIN = "round_robin"
    LEAST_USED = "least_used"
    COMBINED = "combined"
    STRATEGY_CHOICES = [
        (SINGLE, "Single provider only"),
        (PRIORITY, "Priority-based fallback"),
        (QUOTA_AWARE, "Quota-aware distribution"),
        (ROUND_ROBIN, "Round-robin"),
        (LEAST_USED, "Least-used (lowest usage / quota)"),
        (COMBINED, "Combined: quota-aware + priority fallback"),
    ]

    mode = models.CharField(
        max_length=10,
        choices=MODE_CHOICES,
        default=CONSOLE,
        help_text=(
            "Separate SMTP setting: 'Actual' with complete fields below sends through that "
            "SMTP server as a first-class transport. This does not disable API providers; "
            "choose among them with the strategy above."
        ),
    )
    from_address = models.EmailField(
        "from address",
        max_length=254,
        blank=True,
        help_text="The address customers see, and the one every message from this site is sent from.",
    )
    host = models.CharField(max_length=253, blank=True, help_text="smtp.example.com")
    port = models.PositiveIntegerField(default=587)
    username = models.CharField(max_length=254, blank=True)
    password = models.CharField(
        max_length=254,
        blank=True,
        help_text="Saved as typed and never shown again once set. Re-enter it to replace it.",
    )
    use_tls = models.BooleanField(
        "use TLS (STARTTLS)",
        default=True,
        help_text="Plain connection upgraded after it opens, which is what port 587 expects.",
    )
    use_ssl = models.BooleanField(
        "use SSL (implicit)",
        default=False,
        help_text="Encrypted from the first byte, which is what port 465 expects. Leave TLS off then.",
    )

    # --- Multi-provider routing (managed in the admin, no redeploy needed) ---
    strategy = models.CharField(
        max_length=20,
        choices=STRATEGY_CHOICES,
        default=PRIORITY,
        help_text="How the next provider is chosen among enabled, valid, in-quota providers.",
    )
    single_provider = models.ForeignKey(
        "notifications.ProviderConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Used when the strategy is 'Single provider only'.",
    )
    fallback_enabled = models.BooleanField(
        default=True,
        help_text=(
            "When off, a temporary failure of the chosen provider is recorded and retried later "
            "instead of trying the next provider in the same round. The priority/quota/round-robin/"
            "least-used/combined strategies only make sense with this on."
        ),
    )
    allow_uncertain_fallback = models.BooleanField(
        default=False,
        help_text=(
            "Keep OFF: after a timeout the first provider may already have accepted the message, "
            "so trying another provider can send a duplicate. The delivery is parked as 'unknown' "
            "for manual inspection instead."
        ),
    )
    max_provider_attempts = models.PositiveSmallIntegerField(
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        help_text="Maximum providers tried for one delivery in a single processing round.",
    )
    quota_timezone = models.CharField(
        max_length=64,
        default="Asia/Dhaka",
        help_text="Timezone daily/monthly quota windows reset in.",
    )
    round_robin_counter = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        verbose_name = "email settings"
        verbose_name_plural = "email settings"

    def __str__(self):
        return f"Email settings ({self.get_mode_display()} / {self.get_strategy_display()})"

    @property
    def uses_smtp(self):
        return self.mode == self.SMTP

    @property
    def is_smtp_ready(self):
        """SMTP needs a full set of details; a half-filled row is not something to dial."""
        return self.uses_smtp and bool(self.host and self.from_address and self.password)

    @property
    def password_is_set(self):
        return bool(self.password)


class ProviderConfig(models.Model):
    """One configured way mail can leave: Mailjet/Mailtrap/Brevo over HTTPS, SMTP, or console.

    Credentials are write-only in the admin and never shown in list views.
    A blank credential field falls back to the matching environment variable
    (``MAILJET_API_KEY``, ``MAILJET_API_SECRET``, ``MAILTRAP_API_TOKEN``,
    ``BREVO_API_KEY``) so Render can provision keys without the admin UI.
    Quotas here are *internal* limits set by the administrator from the real
    provider account — they are never hardcoded from advertised free tiers.
    """

    MAILJET = "mailjet"
    MAILTRAP = "mailtrap"
    BREVO = "brevo"
    GMAIL = "gmail"
    SMTP = "smtp"
    CONSOLE = "console"
    KIND_CHOICES = [
        (MAILJET, "Mailjet (REST API)"),
        (MAILTRAP, "Mailtrap (REST API)"),
        (BREVO, "Brevo (REST API)"),
        (GMAIL, "Google Gmail (API, OAuth2)"),
        (SMTP, "SMTP"),
        (CONSOLE, "Console (log only, development)"),
    ]

    API = "api"
    SMTP_TYPE = "smtp"
    CONSOLE_TYPE = "console"
    INTEGRATION_TYPE_CHOICES = [
        (API, "API (HTTPS)"),
        (SMTP_TYPE, "SMTP"),
        (CONSOLE_TYPE, "Console"),
    ]

    HEALTH_UNKNOWN = "unknown"
    HEALTH_HEALTHY = "healthy"
    HEALTH_DEGRADED = "degraded"
    HEALTH_DOWN = "down"
    HEALTH_RATE_LIMITED = "rate_limited"
    HEALTH_CHOICES = [
        (HEALTH_UNKNOWN, "Unknown"),
        (HEALTH_HEALTHY, "Healthy"),
        (HEALTH_DEGRADED, "Degraded"),
        (HEALTH_DOWN, "Down"),
        (HEALTH_RATE_LIMITED, "Rate limited"),
    ]

    kind = models.CharField(max_length=20, choices=KIND_CHOICES, unique=True)
    integration_type = models.CharField(
        max_length=10, choices=INTEGRATION_TYPE_CHOICES, default=API
    )
    enabled = models.BooleanField(default=False)
    sender_email = models.EmailField(max_length=254, blank=True)
    sender_name = models.CharField(max_length=120, blank=True)
    priority = models.PositiveSmallIntegerField(
        default=100,
        help_text="Lower runs first in priority / combined strategies.",
    )

    # Credentials (write-only in admin). SMTP password reuses the legacy pattern.
    api_key = models.CharField(max_length=254, blank=True)
    api_secret = models.CharField(max_length=254, blank=True)
    api_token = models.CharField(max_length=254, blank=True)
    smtp_host = models.CharField(max_length=253, blank=True)
    smtp_port = models.PositiveIntegerField(default=587)
    smtp_username = models.CharField(max_length=254, blank=True)
    smtp_password = models.CharField(max_length=254, blank=True)
    smtp_use_tls = models.BooleanField(default=True)
    smtp_use_ssl = models.BooleanField(default=False)
    smtp_timeout = models.PositiveSmallIntegerField(default=15)
    webhook_secret = models.CharField(
        max_length=254,
        blank=True,
        help_text=(
            "Mailtrap: the webhook signing secret (HMAC-SHA256). Brevo: a bearer token you also "
            "set as webhook auth. Mailjet: the basic-auth password embedded in the callback URL."
        ),
    )

    # Internal quota limits. Blank = no internal limit for that window.
    hourly_quota = models.PositiveIntegerField(null=True, blank=True)
    daily_quota = models.PositiveIntegerField(null=True, blank=True)
    monthly_quota = models.PositiveIntegerField(null=True, blank=True)
    safety_margin_percent = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(90)],
        help_text="Leave this much of each configured quota unused (0 = use the full internal quota).",
    )

    # Persistent usage counters + reservation counters (confirmed vs in-flight).
    hourly_used = models.PositiveIntegerField(default=0)
    daily_used = models.PositiveIntegerField(default=0)
    monthly_used = models.PositiveIntegerField(default=0)
    hourly_reserved = models.PositiveIntegerField(default=0)
    daily_reserved = models.PositiveIntegerField(default=0)
    monthly_reserved = models.PositiveIntegerField(default=0)
    hourly_window_start = models.DateTimeField(null=True, blank=True)
    daily_window_start = models.DateField(null=True, blank=True)
    monthly_window_start = models.DateField(null=True, blank=True)

    health_status = models.CharField(
        max_length=20, choices=HEALTH_CHOICES, default=HEALTH_UNKNOWN
    )
    config_valid = models.BooleanField(default=False)
    last_error = models.TextField(blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    rate_limited_until = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["priority", "kind"]
        verbose_name = "email provider"
        verbose_name_plural = "email providers"

    def __str__(self):
        return f"{self.get_kind_display()} ({'enabled' if self.enabled else 'disabled'})"

    def save(self, *args, **kwargs):
        if self.kind in (self.MAILJET, self.MAILTRAP, self.BREVO, self.GMAIL):
            self.integration_type = self.API
        elif self.kind == self.SMTP:
            self.integration_type = self.SMTP_TYPE
        elif self.kind == self.CONSOLE:
            self.integration_type = self.CONSOLE_TYPE
        valid, _ = self.validate_configuration()
        self.config_valid = valid
        super().save(*args, **kwargs)

    # --- Effective credentials: DB value wins, environment is the fallback ---
    @property
    def effective_api_key(self):
        if self.api_key:
            return self.api_key
        if self.kind == self.MAILJET:
            return _env_value("MAILJET_API_KEY", "MAILJET_API_KEY")
        if self.kind == self.BREVO:
            return _env_value("BREVO_API_KEY", "BREVO_API_KEY")
        if self.kind == self.MAILTRAP:
            return _env_value("MAILTRAP_API_TOKEN", "MAILTRAP_API_TOKEN")
        if self.kind == self.GMAIL:
            # Gmail reuses api_key as the OAuth2 client ID.
            return _env_value("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_ID")
        return ""

    @property
    def effective_api_secret(self):
        if self.api_secret:
            return self.api_secret
        if self.kind == self.GMAIL:
            # Gmail reuses api_secret as the OAuth2 client secret.
            return _env_value("GOOGLE_CLIENT_SECRET", "GOOGLE_CLIENT_SECRET")
        return _env_value("MAILJET_API_SECRET", "MAILJET_API_SECRET")

    @property
    def effective_api_token(self):
        if self.api_token:
            return self.api_token
        if self.kind == self.MAILTRAP:
            return _env_value("MAILTRAP_API_TOKEN", "MAILTRAP_API_TOKEN")
        if self.kind == self.GMAIL:
            # Gmail reuses api_token as the OAuth2 refresh token.
            return _env_value("GOOGLE_REFRESH_TOKEN", "GOOGLE_REFRESH_TOKEN")
        return self.effective_api_key

    @property
    def effective_smtp_password(self):
        if self.smtp_password:
            return self.smtp_password
        return _env_value("EMAIL_PASSWORD", "EMAIL_PASSWORD") if self.kind == self.SMTP else ""

    @property
    def secret_values(self):
        return [
            value
            for value in (
                self.api_key,
                self.api_secret,
                self.api_token,
                self.smtp_password,
                self.webhook_secret,
                self.effective_api_key,
                self.effective_api_secret,
                self.effective_api_token,
                self.effective_smtp_password,
            )
            if value
        ]

    def validate_configuration(self):
        """Pure (no network) configuration check. Returns ``(ok, message)``."""
        errors = self.configuration_errors()
        return (not errors), ("; ".join(errors))

    def configuration_errors(self):
        errors = []
        if self.kind == self.CONSOLE:
            return errors
        if not self.sender_email or "@" not in self.sender_email:
            errors.append("sender email is missing or invalid")
        if self.kind == self.MAILJET:
            if not self.effective_api_key:
                errors.append("Mailjet API key is missing")
            if not self.effective_api_secret:
                errors.append("Mailjet secret key is missing")
        elif self.kind == self.MAILTRAP:
            if not self.effective_api_token:
                errors.append("Mailtrap API token is missing")
        elif self.kind == self.BREVO:
            if not self.effective_api_key:
                errors.append("Brevo API key is missing")
        elif self.kind == self.GMAIL:
            if not self.effective_api_key:
                errors.append("Google OAuth2 client ID is missing (api_key field or GOOGLE_CLIENT_ID)")
            if not self.effective_api_secret:
                errors.append("Google OAuth2 client secret is missing (api_secret field or GOOGLE_CLIENT_SECRET)")
            if not self.effective_api_token:
                errors.append("Google OAuth2 refresh token is missing (api_token field or GOOGLE_REFRESH_TOKEN)")
        elif self.kind == self.SMTP:
            if not self.smtp_host:
                errors.append("SMTP host is missing")
            if not self.effective_smtp_password:
                errors.append("SMTP password is missing")
            if self.smtp_use_tls and self.smtp_use_ssl:
                errors.append("choose STARTTLS or implicit SSL for SMTP, not both")
            if not self.smtp_port:
                errors.append("SMTP port is missing")
        return errors

    # --- Quota windows / remaining (pure reads; mutation happens under lock) ---
    def effective_limit(self, quota):
        if quota is None:
            return None
        margin = self.safety_margin_percent or 0
        limit = int(quota * (100 - margin) // 100) if margin else int(quota)
        if quota > 0 and limit == 0:
            limit = 1
        return limit

    def _window_values(self, tz_name, now=None):
        hour_start, day_start, month_start = quota_windows(now, tz_name)
        hourly_used = self.hourly_used if self.hourly_window_start == hour_start else 0
        hourly_reserved = self.hourly_reserved if self.hourly_window_start == hour_start else 0
        daily_used = self.daily_used if self.daily_window_start == day_start else 0
        daily_reserved = self.daily_reserved if self.daily_window_start == day_start else 0
        monthly_used = self.monthly_used if self.monthly_window_start == month_start else 0
        monthly_reserved = self.monthly_reserved if self.monthly_window_start == month_start else 0
        return {
            "hourly": (hourly_used, hourly_reserved, self.hourly_quota),
            "daily": (daily_used, daily_reserved, self.daily_quota),
            "monthly": (monthly_used, monthly_reserved, self.monthly_quota),
        }

    def remaining(self, tz_name="Asia/Dhaka", now=None):
        """Remaining internal quota per window; ``None`` entries mean unlimited."""
        out = {}
        for name, (used, reserved, quota) in self._window_values(tz_name, now).items():
            limit = self.effective_limit(quota)
            out[name] = None if limit is None else max(0, limit - used - reserved)
        return out

    def quota_exhausted(self, tz_name="Asia/Dhaka", now=None):
        return any(value == 0 for value in self.remaining(tz_name, now).values() if value is not None)

    def usage_ratio(self, tz_name="Asia/Dhaka", now=None):
        """Highest used+reserved fraction across configured windows (0 if unlimited)."""
        ratios = []
        for used, reserved, quota in self._window_values(tz_name, now).values():
            limit = self.effective_limit(quota)
            if limit:
                ratios.append((used + reserved) / limit)
        return max(ratios) if ratios else 0.0

    def _reset_windows_locked(self, tz_name, now=None):
        hour_start, day_start, month_start = quota_windows(now, tz_name)
        changed = False
        if self.hourly_window_start != hour_start:
            self.hourly_window_start = hour_start
            self.hourly_used = 0
            self.hourly_reserved = 0
            changed = True
        if self.daily_window_start != day_start:
            self.daily_window_start = day_start
            self.daily_used = 0
            self.daily_reserved = 0
            changed = True
        if self.monthly_window_start != month_start:
            self.monthly_window_start = month_start
            self.monthly_used = 0
            self.monthly_reserved = 0
            changed = True
        return changed

    @classmethod
    def reserve_quota(cls, pk, tz_name="Asia/Dhaka", now=None):
        # Bounded retry on transient lock contention (SQLite "database is
        # locked" in tests; a Postgres deadlock/serialization hiccup in prod):
        # a lock error must never turn into a lost or double-counted send.
        for attempt in range(5):
            try:
                return cls._reserve_quota_once(pk, tz_name, now)
            except OperationalError:
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))

    @classmethod
    def _reserve_quota_once(cls, pk, tz_name="Asia/Dhaka", now=None):
        """Atomically reserve one send slot. Returns False when quota is exhausted.

        Unsaved/transient providers (pk=None, the legacy fallback) are unlimited.
        """
        if pk is None:
            return True
        with transaction.atomic():
            provider = cls.objects.select_for_update().get(pk=pk)
            provider._reset_windows_locked(tz_name, now)
            if provider.quota_exhausted(tz_name, now):
                provider.save(update_fields=[
                    "hourly_window_start", "daily_window_start", "monthly_window_start",
                    "hourly_used", "daily_used", "monthly_used",
                    "hourly_reserved", "daily_reserved", "monthly_reserved", "updated_at",
                ])
                return False
            provider.hourly_reserved += 1
            provider.daily_reserved += 1
            provider.monthly_reserved += 1
            provider.save(update_fields=[
                "hourly_window_start", "daily_window_start", "monthly_window_start",
                "hourly_used", "daily_used", "monthly_used",
                "hourly_reserved", "daily_reserved", "monthly_reserved", "updated_at",
            ])
            return True

    @classmethod
    def _settle_quota(cls, pk, tz_name="Asia/Dhaka", now=None, uncertain=False):
        for attempt in range(5):
            try:
                return cls._settle_quota_once(pk, tz_name, now, uncertain)
            except OperationalError:
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))

    @classmethod
    def _settle_quota_once(cls, pk, tz_name="Asia/Dhaka", now=None, uncertain=False):
        if pk is None:
            return
        with transaction.atomic():
            provider = cls.objects.select_for_update().filter(pk=pk).first()
            if provider is None:
                return
            provider._reset_windows_locked(tz_name, now)
            provider.hourly_reserved = max(0, provider.hourly_reserved - 1)
            provider.daily_reserved = max(0, provider.daily_reserved - 1)
            provider.monthly_reserved = max(0, provider.monthly_reserved - 1)
            if uncertain:
                # The provider may have accepted it: count conservatively as used.
                provider.hourly_used += 1
                provider.daily_used += 1
                provider.monthly_used += 1
            provider.save(update_fields=[
                "hourly_window_start", "daily_window_start", "monthly_window_start",
                "hourly_used", "daily_used", "monthly_used",
                "hourly_reserved", "daily_reserved", "monthly_reserved", "updated_at",
            ])

    @classmethod
    def confirm_quota(cls, pk, tz_name="Asia/Dhaka", now=None):
        """Settle a reservation as a consumed slot (reserved -> used).

        Used both for confirmed acceptance and for uncertain outcomes, where
        the provider may have accepted the message and counting it is the
        conservative choice.
        """
        cls._settle_quota(pk, tz_name, now, uncertain=True)

    @classmethod
    def release_quota(cls, pk, tz_name="Asia/Dhaka", now=None):
        cls._settle_quota(pk, tz_name, now, uncertain=False)

    def next_quota_reset_at(self, tz_name="Asia/Dhaka", now=None):
        """Earliest moment a currently-exhausted window opens again."""
        hour_start, day_start, month_start = quota_windows(now, tz_name)
        candidates = []
        remaining = self.remaining(tz_name, now)
        if remaining.get("hourly") == 0:
            candidates.append(hour_start + timedelta(hours=1))
        if remaining.get("daily") == 0:
            tz = ZoneInfo(tz_name) if tz_name else ZoneInfo("Asia/Dhaka")
            from datetime import datetime, time as dt_time
            candidates.append(datetime.combine(day_start + timedelta(days=1), dt_time.min, tzinfo=tz))
        if remaining.get("monthly") == 0:
            tz = ZoneInfo(tz_name) if tz_name else ZoneInfo("Asia/Dhaka")
            from datetime import datetime, time as dt_time
            next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
            candidates.append(datetime.combine(next_month, dt_time.min, tzinfo=tz))
        return min(candidates) if candidates else None

    def is_eligible(self, tz_name="Asia/Dhaka", now=None):
        if not self.enabled:
            return False
        valid, _ = self.validate_configuration()
        if not valid:
            return False
        if self.rate_limited_until and self.rate_limited_until > (now or timezone.now()):
            return False
        if self.health_status == self.HEALTH_DOWN:
            return False
        return not self.quota_exhausted(tz_name, now)


class Notification(models.Model):
    """A message the site owes somebody, kept in the database until it is really delivered.

    The row is the retry plan: a worker that fails leaves it pending with a later
    ``next_attempt_at``, and the scheduled sweep keeps handing due rows back to the workers.
    Nothing is lost if the queue, the worker or the mail server is down when the order arrives.
    """

    EMAIL = "email"
    SMS = "sms"
    CHANNEL_CHOICES = [
        (EMAIL, "Email"),
        (SMS, "SMS"),
    ]

    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    STATUS_CHOICES = [
        (PENDING, "Waiting to be sent"),
        (SENT, "Sent"),
        (FAILED, "Gave up"),
    ]

    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES, default=EMAIL)
    order = models.ForeignKey(
        "foods.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications",
    )
    recipient = models.CharField(max_length=254, help_text="Email address or phone number, depending on the channel.")
    subject = models.CharField(max_length=255, blank=True)
    body = models.TextField(help_text="Rendered when the order was placed, so the customer gets what they were told then.")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=5)
    last_error = models.TextField(blank=True)
    next_attempt_at = models.DateTimeField(default=timezone.now, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["status", "next_attempt_at"], name="notification_due_lookup"),
        ]
        verbose_name = "notification"
        verbose_name_plural = "notifications"

    def __str__(self):
        return f"{self.get_channel_display()} to {self.recipient} ({self.get_status_display()})"

    @property
    def can_retry(self):
        return self.attempts < self.max_attempts

    def retry_in(self):
        """How long to wait after a failed try: the environment's base doubled per attempt, clipped."""
        seconds = min(
            settings.NOTIFICATION_RETRY_BASE_SECONDS * 2 ** max(self.attempts - 1, 0),
            settings.NOTIFICATION_RETRY_MAX_SECONDS,
        )
        return timedelta(seconds=seconds)

    def mark_attempted(self):
        """Count the try and push the row out of the sweep's reach until the backoff has passed.

        The new ``next_attempt_at`` doubles as the lease: a second worker that looks for this
        row while it is still being sent finds it due in the future and leaves it alone.
        """
        self.attempts += 1
        self.status = self.PENDING
        self.next_attempt_at = timezone.now() + self.retry_in()
        self.save(update_fields=["attempts", "status", "next_attempt_at", "updated_at"])

    def mark_sent(self):
        self.status = self.SENT
        self.sent_at = timezone.now()
        self.next_attempt_at = self.sent_at
        self.last_error = ""
        self.save(update_fields=["status", "sent_at", "next_attempt_at", "last_error", "updated_at"])

    def record_failure(self, error, permanent=False):
        """Keep the backoff the attempt already set; only give up once the attempts run out.

        ``permanent`` failures (invalid recipient, rejected message) give up at
        once: retrying them through another round would only re-send to the
        same bad address.
        """
        self.last_error = str(error)[:2000]
        if permanent or not self.can_retry:
            self.status = self.FAILED
        self.save(update_fields=["last_error", "status", "updated_at"])


class EmailDelivery(models.Model):
    """Persistent outbox row for one email request, whatever asked for it.

    Distinct from ``Notification`` only in that it also covers mail sent
    through Django's ``django.core.mail`` API (which has no Notification row)
    and records the *provider* lifecycle: accepted != delivered. When both
    exist they are linked 1:1 and the dispatcher keeps their retry states in
    step (the Notification row remains the sweep schedule for queued mail).
    Bodies are stored so a retry sends what was rendered at the business
    event; they are never written to logs.
    """

    REGISTRATION = "registration"
    VERIFICATION = "verification"
    WELCOME = "welcome"
    PASSWORD_RESET = "password_reset"
    PASSWORD_CHANGE_CODE = "password_change_code"
    ORDER_CONFIRMATION = "order_confirmation"
    ORDER_STATUS = "order_status"
    PAYMENT = "payment"
    TEST = "test"
    GENERAL = "general"
    OTHER = "other"
    CATEGORY_CHOICES = [
        (REGISTRATION, "User registration"),
        (VERIFICATION, "Email verification"),
        (WELCOME, "Welcome email"),
        (PASSWORD_RESET, "Password reset"),
        (PASSWORD_CHANGE_CODE, "Password-change code"),
        (ORDER_CONFIRMATION, "Order confirmation"),
        (ORDER_STATUS, "Order status update"),
        (PAYMENT, "Payment notification"),
        (TEST, "Test email"),
        (GENERAL, "General notification"),
        (OTHER, "Other"),
    ]

    PENDING = "pending"
    PROCESSING = "processing"
    ACCEPTED = "accepted"
    DELIVERED = "delivered"
    FAILED = "failed"
    RETRYING = "retrying"
    DEFERRED = "deferred"
    BOUNCED = "bounced"
    REJECTED = "rejected"
    UNKNOWN = "unknown"
    STATUS_CHOICES = [
        (PENDING, "Pending"),
        (PROCESSING, "Processing"),
        (ACCEPTED, "Accepted by provider"),
        (DELIVERED, "Delivered"),
        (FAILED, "Failed"),
        (RETRYING, "Retrying"),
        (DEFERRED, "Deferred (quota / rate limit)"),
        (BOUNCED, "Bounced"),
        (REJECTED, "Rejected"),
        (UNKNOWN, "Unknown outcome"),
    ]
    TERMINAL_STATUSES = {ACCEPTED, DELIVERED, FAILED, BOUNCED, REJECTED}

    delivery_uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    category = models.CharField(max_length=32, choices=CATEGORY_CHOICES, default=GENERAL, db_index=True)
    recipient = models.EmailField(max_length=254, db_index=True)
    recipients = models.JSONField(default=list, blank=True)
    cc_recipients = models.JSONField(default=list, blank=True)
    bcc_recipients = models.JSONField(default=list, blank=True)
    reply_to_recipients = models.JSONField(default=list, blank=True)
    from_email = models.CharField(max_length=254, blank=True)
    subject = models.CharField(max_length=255, blank=True)
    text_body = models.TextField(blank=True)
    html_body = models.TextField(blank=True)
    headers = models.JSONField(default=dict, blank=True)
    attachments = models.JSONField(default=list, blank=True)

    provider = models.ForeignKey(
        ProviderConfig,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="deliveries",
    )
    integration_type = models.CharField(max_length=10, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=PENDING, db_index=True)
    provider_message_id = models.CharField(max_length=255, blank=True, db_index=True)
    business_event_key = models.CharField(max_length=255, blank=True, db_index=True)
    idempotency_key = models.CharField(max_length=80, blank=True, editable=False)

    notification = models.OneToOneField(
        Notification,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="email_delivery",
    )
    order = models.ForeignKey(
        "foods.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="email_deliveries",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="email_deliveries",
    )

    attempts = models.PositiveIntegerField(default=0, help_text="Processing rounds, not provider attempts.")
    max_attempts = models.PositiveIntegerField(default=5)
    last_error = models.TextField(blank=True)
    error_category = models.CharField(max_length=40, blank=True)
    next_attempt_at = models.DateTimeField(default=timezone.now, db_index=True)
    processing_started_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["status", "next_attempt_at"], name="email_due_lookup"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["business_event_key"],
                condition=models.Q(business_event_key__gt=""),
                name="uniq_email_business_event",
            )
        ]
        verbose_name = "email delivery"
        verbose_name_plural = "email deliveries"

    def __str__(self):
        return f"{self.delivery_uuid} to {self.recipient} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        if not self.idempotency_key:
            self.idempotency_key = str(self.delivery_uuid)
        if not self.recipient and self.recipients:
            self.recipient = str(self.recipients[0])
        super().save(*args, **kwargs)

    @property
    def can_retry(self):
        return self.attempts < self.max_attempts


class EmailDeliveryAttempt(models.Model):
    """One provider submission attempt inside a processing round."""

    ACCEPTED = "accepted"
    TEMPORARY = "temporary_failure"
    PERMANENT = "permanent_failure"
    UNCERTAIN = "uncertain"
    QUOTA = "quota_exhausted"
    SKIPPED = "skipped"
    RESULT_CHOICES = [
        (ACCEPTED, "Accepted by provider"),
        (TEMPORARY, "Temporary failure"),
        (PERMANENT, "Permanent failure"),
        (UNCERTAIN, "Uncertain outcome"),
        (QUOTA, "Quota exhausted"),
        (SKIPPED, "Skipped (not eligible)"),
    ]

    delivery = models.ForeignKey(EmailDelivery, on_delete=models.CASCADE, related_name="attempts_history")
    provider = models.ForeignKey(
        ProviderConfig, on_delete=models.SET_NULL, null=True, blank=True, related_name="attempts_history"
    )
    provider_kind = models.CharField(max_length=20, blank=True)
    attempt_number = models.PositiveIntegerField(default=1)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    http_status = models.PositiveIntegerField(null=True, blank=True)
    provider_message_id = models.CharField(max_length=255, blank=True)
    result = models.CharField(max_length=20, choices=RESULT_CHOICES, default=SKIPPED)
    error_category = models.CharField(max_length=40, blank=True)
    error_detail = models.TextField(blank=True, help_text="Sanitized: secrets are stripped before storage.")
    is_fallback = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["attempt_number", "pk"]
        verbose_name = "email delivery attempt"
        verbose_name_plural = "email delivery attempts"

    def __str__(self):
        return f"Attempt {self.attempt_number} for {self.delivery_id}: {self.result}"


class ProviderWebhookEvent(models.Model):
    """One provider delivery event, stored once (idempotent by fingerprint)."""

    provider = models.ForeignKey(
        ProviderConfig, on_delete=models.SET_NULL, null=True, blank=True, related_name="webhook_events"
    )
    provider_kind = models.CharField(max_length=20, blank=True, db_index=True)
    delivery = models.ForeignKey(
        EmailDelivery, on_delete=models.SET_NULL, null=True, blank=True, related_name="webhook_events"
    )
    provider_message_id = models.CharField(max_length=255, blank=True, db_index=True)
    event_type = models.CharField(max_length=40, blank=True, db_index=True)
    event_at = models.DateTimeField(null=True, blank=True)
    fingerprint = models.CharField(max_length=64, unique=True)
    payload = models.JSONField(default=dict, blank=True)
    processed = models.BooleanField(default=False)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-received_at",)
        verbose_name = "provider webhook event"
        verbose_name_plural = "provider webhook events"

    def __str__(self):
        return f"{self.provider_kind} {self.event_type} {self.provider_message_id}"


class EmailTaskLog(models.Model):
    """One recorded run of a mail task/sweep: what it found and what it did.

    Django-Q's own task rows only say "succeeded"; this row says how many
    notifications/deliveries were due, enqueued, accepted, failed, deferred
    or unknown, and carries one sanitized detail entry per item (ids,
    provider, status, error category — never bodies, tokens or credentials),
    so an admin can answer "what actually happened?" without reading logs.
    """

    SUCCESS = "success"
    FAILED = "failed"
    PARTIAL = "partial"
    SKIPPED = "skipped"
    STATUS_CHOICES = [
        (SUCCESS, "Success"),
        (FAILED, "Failed"),
        (PARTIAL, "Partial"),
        (SKIPPED, "Skipped (nothing due)"),
    ]

    task_label = models.CharField(max_length=80, db_index=True)
    func = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=SUCCESS, db_index=True)
    started_at = models.DateTimeField(default=timezone.now, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    due_count = models.PositiveIntegerField(default=0)
    enqueued_count = models.PositiveIntegerField(default=0)
    accepted_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    deferred_count = models.PositiveIntegerField(default=0)
    unknown_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    details = models.JSONField(default=list, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-started_at",)
        verbose_name = "email task log"
        verbose_name_plural = "email task logs"

    def __str__(self):
        return f"{self.task_label} ({self.get_status_display()}) at {self.started_at:%Y-%m-%d %H:%M}"
