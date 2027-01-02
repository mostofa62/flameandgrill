import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from solo.models import SingletonModel


class PaymentSetting(SingletonModel):
    """Checkout payment methods and credentials, managed from admin.

    Database values take priority; when a credential field is blank the matching
    environment variable is used as a fallback (see flame_grill/settings.py). This lets a
    deployment start from .env, then switch keys/mode from admin without a redeploy.
    """

    SANDBOX = "sandbox"
    LIVE = "live"
    ENVIRONMENT_CHOICES = [
        (SANDBOX, "Sandbox (test cards, no real charges)"),
        (LIVE, "Live (real charges)"),
    ]

    cash_enabled = models.BooleanField(
        default=True,
        verbose_name="Enable cash",
        help_text="Customers can pay cash on delivery or at the counter.",
    )
    square_enabled = models.BooleanField(
        default=False,
        verbose_name="Enable Square card payments",
        help_text="Requires a complete set of credentials for the selected environment.",
    )
    square_environment = models.CharField(
        max_length=10,
        choices=ENVIRONMENT_CHOICES,
        default=SANDBOX,
        verbose_name="Square environment",
        help_text="Choose which set of Square credentials (and API host) is active.",
    )

    square_sandbox_application_id = models.CharField(
        max_length=128, blank=True, verbose_name="Sandbox Application ID"
    )
    square_sandbox_access_token = models.CharField(
        max_length=255, blank=True, verbose_name="Sandbox Access Token"
    )
    square_sandbox_location_id = models.CharField(
        max_length=128, blank=True, verbose_name="Sandbox Location ID"
    )
    square_live_application_id = models.CharField(
        max_length=128, blank=True, verbose_name="Live Application ID"
    )
    square_live_access_token = models.CharField(
        max_length=255, blank=True, verbose_name="Live Access Token"
    )
    square_live_location_id = models.CharField(
        max_length=128, blank=True, verbose_name="Live Location ID"
    )

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "payment setting"
        verbose_name_plural = "payment settings"

    def __str__(self):
        return "Payment settings"

    def _credential(self, db_value, env_name):
        value = (db_value or "").strip()
        if value:
            return value
        return (getattr(settings, env_name, "") or "").strip()

    def active_square_config(self):
        """The credentials for the currently selected Square environment."""
        if self.square_environment == self.LIVE:
            application_id = self._credential(
                self.square_live_application_id, "SQUARE_LIVE_APPLICATION_ID"
            )
            access_token = self._credential(
                self.square_live_access_token, "SQUARE_LIVE_ACCESS_TOKEN"
            )
            location_id = self._credential(
                self.square_live_location_id, "SQUARE_LIVE_LOCATION_ID"
            )
            api_base = "https://connect.squareup.com"
        else:
            application_id = self._credential(
                self.square_sandbox_application_id, "SQUARE_SANDBOX_APPLICATION_ID"
            )
            access_token = self._credential(
                self.square_sandbox_access_token, "SQUARE_SANDBOX_ACCESS_TOKEN"
            )
            location_id = self._credential(
                self.square_sandbox_location_id, "SQUARE_SANDBOX_LOCATION_ID"
            )
            api_base = "https://connect.squareupsandbox.com"
        return {
            "environment": self.square_environment,
            "application_id": application_id,
            "access_token": access_token,
            "location_id": location_id,
            "api_base": api_base,
            "configured": bool(application_id and access_token and location_id),
        }

    @property
    def square_configured(self):
        return self.active_square_config()["configured"]

    @property
    def square_usable(self):
        return bool(self.square_enabled and self.square_configured)

    def available_payment_methods(self):
        """Values from foods.models.Order.PAYMENT_CHOICES that checkout may offer."""
        methods = []
        if self.cash_enabled:
            methods.append("cash")
        if self.square_usable:
            methods.append("square")
        return methods

    def clean(self):
        errors = {}
        if not self.cash_enabled and not self.square_enabled:
            errors["cash_enabled"] = "Enable at least one payment method (cash or Square)."
        if self.square_enabled and not self.square_configured:
            env_label = self.get_square_environment_display()
            errors["square_enabled"] = (
                f"Square is enabled but the {self.square_environment} Application ID, "
                "Access Token and Location ID are not all set (in admin or environment variables)."
            )
        if errors:
            raise ValidationError(errors)

    @property
    def square_sdk_config(self):
        """Public config safe to hand to the browser (never the access token)."""
        config = self.active_square_config()
        if not self.square_usable:
            return None
        return {
            "environment": config["environment"],
            "application_id": config["application_id"],
            "location_id": config["location_id"],
        }


class Transaction(models.Model):
    """Common payment transaction ledger shared by every gateway (cash, Square, later Stripe)."""

    PROVIDER_CASH = "cash"
    PROVIDER_SQUARE = "square"
    PROVIDER_CHOICES = [
        (PROVIDER_CASH, "Cash"),
        (PROVIDER_SQUARE, "Square"),
    ]

    STATUS_PENDING = "pending"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_REFUNDED = "refunded"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
        (STATUS_REFUNDED, "Refunded"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    order = models.ForeignKey(
        "foods.Order", on_delete=models.CASCADE, related_name="transactions"
    )
    provider = models.CharField(max_length=20, choices=PROVIDER_CHOICES)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_PENDING)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3)
    reference = models.CharField(max_length=40, unique=True, editable=False)
    provider_reference = models.CharField(
        max_length=128,
        blank=True,
        help_text="Gateway payment/transaction ID (for example the Square payment ID).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["order", "-created_at"]),
            models.Index(fields=["provider", "status"]),
        ]

    def __str__(self):
        return f"{self.get_provider_display()} {self.reference} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = "TXN-" + uuid.uuid4().hex[:16].upper()
        super().save(*args, **kwargs)


class SquareTransaction(models.Model):
    """Square-specific details linked 1:1 to the common Transaction row."""

    transaction = models.OneToOneField(
        Transaction, on_delete=models.CASCADE, related_name="square"
    )
    environment = models.CharField(max_length=10)
    idempotency_key = models.CharField(max_length=128, unique=True)
    square_payment_id = models.CharField(max_length=128, blank=True)
    square_order_id = models.CharField(max_length=128, blank=True)
    location_id = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=64, blank=True)
    card_brand = models.CharField(max_length=64, blank=True)
    card_last4 = models.CharField(max_length=4, blank=True)
    receipt_url = models.URLField(max_length=500, blank=True)
    raw_response = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Square transaction"
        verbose_name_plural = "Square transactions"

    def __str__(self):
        return f"Square {self.square_payment_id or self.idempotency_key}"
