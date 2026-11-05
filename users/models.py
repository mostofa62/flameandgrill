import math
import secrets
import string
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.core.validators import MaxValueValidator, MinValueValidator
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from solo.models import SingletonModel

from .groups import CUSTOMER, CUSTOMER_MANAGER
from .managers import UserManager


class User(AbstractBaseUser, PermissionsMixin):
    """Account identified by email only — this project deliberately has no usernames."""

    email = models.EmailField("email address", max_length=254, unique=True)
    full_name = models.CharField("full name", max_length=120, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        verbose_name = "user"
        verbose_name_plural = "users"
        ordering = ["email"]

    def __str__(self):
        return self.full_name or self.email

    def clean(self):
        # The address is the identity, so the uniqueness check that runs before save has to
        # see the same value that save() will store — otherwise "RAHIM@x.com" sails through
        # validation and then hits the unique index as "rahim@x.com" with a 500.
        if self.email:
            self.email = self.email.strip().lower()
        super().clean()

    def save(self, *args, **kwargs):
        # One identity per address, whatever the case it was typed in.
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    def get_full_name(self):
        return self.full_name

    def get_short_name(self):
        return self.full_name.split(" ", 1)[0] if self.full_name else self.email.split("@")[0]

    @property
    def is_provisional(self):
        """True for the accounts a guest order leaves behind: no password has ever been set."""
        return not self.has_usable_password()


class Customer(User):
    """Storefront sign-ups, listed on their own because the group says who they are."""

    group_name = CUSTOMER

    class Meta:
        proxy = True
        verbose_name = "customer"
        verbose_name_plural = "customers"


class CustomerManager(User):
    """Menu editors: the staff accounts carrying the customer manager group."""

    group_name = CUSTOMER_MANAGER

    class Meta:
        proxy = True
        verbose_name = "customer manager"
        verbose_name_plural = "customer managers"


class OtpSetting(SingletonModel):
    """One row deciding whether a customer has to show an emailed code before a new password lands.

    The code is what replaced "type your old password again" on the storefront: typing the old
    one proves nothing to anyone who can already read the mailbox, and it locks people out of
    accounts they never set a password for. Accounts edited in the admin sit outside this row -
    whoever is in there already signed in as staff.
    """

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
        verbose_name = "password code settings"
        verbose_name_plural = "password code settings"

    def __str__(self):
        return f"Password codes ({'required' if self.enabled else 'off'})"


class OtpChallenge(models.Model):
    """A code the site emailed and is still willing to take back.

    Only the hash is stored, so the admin list shows who asked and how many tries are left but
    never the code itself. Reading a code while debugging is what the console email mode is for.
    """

    PASSWORD_CHANGE = "password_change"
    PURPOSE_CHOICES = [(PASSWORD_CHANGE, "Changing a password")]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="otp_challenges")
    purpose = models.CharField(max_length=32, choices=PURPOSE_CHOICES, default=PASSWORD_CHANGE)
    code_hash = models.CharField(max_length=255)
    expires_at = models.DateTimeField(db_index=True)
    verify_attempts = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["user", "purpose", "consumed_at"], name="otp_current_lookup"),
        ]
        verbose_name = "password code"
        verbose_name_plural = "password codes"

    def __str__(self):
        return f"{self.get_purpose_display()} for {self.user.email} ({self.state()})"

    @classmethod
    def issue(cls, user, setting, purpose=PASSWORD_CHANGE):
        """Write a fresh code and hand back the digits, which only the email ever sees."""
        code = "".join(secrets.choice(string.digits) for _ in range(setting.code_length))
        challenge = cls.objects.create(
            user=user,
            purpose=purpose,
            code_hash=make_password(code),
            expires_at=timezone.now() + timedelta(minutes=setting.expires_minutes),
        )
        # One live code per account and purpose: anything still outstanding dies when the new
        # one goes out, so a stale mailbox entry cannot be traded in later.
        cls.objects.filter(user=user, purpose=purpose, consumed_at__isnull=True).exclude(
            pk=challenge.pk
        ).update(consumed_at=timezone.now())
        return challenge, code

    @classmethod
    def current(cls, user, purpose=PASSWORD_CHANGE):
        """The newest code not yet used or burnt, live or expired, or None."""
        return (
            cls.objects.filter(user=user, purpose=purpose, consumed_at__isnull=True)
            .order_by("-created_at")
            .first()
        )

    @classmethod
    def resend_in(cls, user, setting, purpose=PASSWORD_CHANGE):
        """Seconds until this account may be emailed another code."""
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
        """How long a code like this one was meant to live, so the page can size its countdown."""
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
        """Close a code that has run out of time or of tries, so nothing counts it again."""
        if self.consumed_at is None:
            self.consumed_at = timezone.now()
            self.save(update_fields=["consumed_at"])

    def register_wrong_entry(self, setting):
        """Count the attempt and burn the code once they run out."""
        self.verify_attempts += 1
        self.save(update_fields=["verify_attempts"])
        if self.verify_attempts >= setting.max_verify_attempts:
            self.expire()
