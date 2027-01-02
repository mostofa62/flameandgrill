from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from solo.models import SingletonModel
import math
import secrets
import string
from datetime import timedelta


class OtpSetting(SingletonModel):
    """Settings for storefront password-change OTP."""

    enabled = models.BooleanField(
        "email a code before a password changes",
        default=True,
        help_text="Off leaves the storefront page asking for the new password only, and nothing is emailed.",
    )
    code_length = models.PositiveSmallIntegerField(
        default=6,
        validators=[MinValueValidator(4), MaxValueValidator(10)],
        help_text="How many digits the code has.",
    )
    expires_minutes = models.PositiveSmallIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
        help_text="How long one code is accepted for.",
    )
    resend_seconds = models.PositiveSmallIntegerField(
        default=60,
        validators=[MinValueValidator(0), MaxValueValidator(600)],
        help_text="Wait between two codes for the same account. Zero lets the page ask as often as it likes.",
    )
    max_verify_attempts = models.PositiveSmallIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(20)],
        help_text="Wrong entries a code survives before it is burnt and another one has to be emailed.",
    )
    max_sends_per_day = models.PositiveSmallIntegerField(
        default=10,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Codes one account may be sent in a rolling 24 hours.",
    )

    class Meta:
        db_table = "users_otpsetting"
        verbose_name = "password code settings"
        verbose_name_plural = "password code settings"

    def __str__(self):
        return f"Password codes ({'required' if self.enabled else 'off'})"


class OtpChallenge(models.Model):
    """A one-time code issued for a user action."""

    PASSWORD_CHANGE = "password_change"
    PURPOSE_CHOICES = [(PASSWORD_CHANGE, "Changing a password")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="otp_challenges")
    purpose = models.CharField(max_length=32, choices=PURPOSE_CHOICES, default=PASSWORD_CHANGE)
    code_hash = models.CharField(max_length=255)
    expires_at = models.DateTimeField(db_index=True)
    verify_attempts = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "users_otpchallenge"
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["user", "purpose", "consumed_at"], name="otp_current_lookup")]
        verbose_name = "password code"
        verbose_name_plural = "password codes"

    def __str__(self):
        return f"{self.get_purpose_display()} for {self.user.email} ({self.state()})"

    @classmethod
    def issue(cls, user, setting, purpose=PASSWORD_CHANGE):
        code = "".join(secrets.choice(string.digits) for _ in range(setting.code_length))
        challenge = cls.objects.create(
            user=user,
            purpose=purpose,
            code_hash=make_password(code),
            expires_at=timezone.now() + timedelta(minutes=setting.expires_minutes),
        )
        cls.objects.filter(user=user, purpose=purpose, consumed_at__isnull=True).exclude(
            pk=challenge.pk
        ).update(consumed_at=timezone.now())
        return challenge, code

    @classmethod
    def current(cls, user, purpose=PASSWORD_CHANGE):
        return (
            cls.objects.filter(user=user, purpose=purpose, consumed_at__isnull=True)
            .order_by("-created_at")
            .first()
        )

    @classmethod
    def resend_in(cls, user, setting, purpose=PASSWORD_CHANGE):
        if not setting.resend_seconds:
            return 0
        last = cls.objects.filter(user=user, purpose=purpose).order_by("-created_at").first()
        if last is None:
            return 0
        wait = last.created_at + timedelta(seconds=setting.resend_seconds) - timezone.now()
        return max(0, math.ceil(wait.total_seconds()))

    @classmethod
    def sends_in_window(cls, user, purpose=PASSWORD_CHANGE):
        return cls.objects.filter(
            user=user, purpose=purpose, created_at__gte=timezone.now() - timedelta(hours=24)
        ).count()

    def is_live(self, now=None):
        now = now or timezone.now()
        return self.consumed_at is None and now < self.expires_at

    def seconds_left(self):
        return max(0, math.ceil((self.expires_at - timezone.now()).total_seconds()))

    def window_seconds(self):
        return max(1, math.ceil((self.expires_at - self.created_at).total_seconds()))

    def state(self):
        if self.consumed_at is not None:
            return "used"
        return "live" if self.is_live() else "expired"

    def matches(self, code):
        return self.is_live() and bool(code) and check_password(code, self.code_hash)

    def consume(self):
        self.consumed_at = timezone.now()
        self.save(update_fields=["consumed_at"])

    def expire(self):
        if self.consumed_at is None:
            self.consumed_at = timezone.now()
            self.save(update_fields=["consumed_at"])

    def register_wrong_entry(self, setting):
        self.verify_attempts += 1
        self.save(update_fields=["verify_attempts"])
        if self.verify_attempts >= setting.max_verify_attempts:
            self.expire()
