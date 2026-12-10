from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from solo.models import SingletonModel


class EmailSetting(SingletonModel):
    """One-row mail configuration edited from the admin: where order emails go and how they leave."""

    CONSOLE = "console"
    SMTP = "smtp"
    MODE_CHOICES = [
        (CONSOLE, "Console (write to the server log, never really send)"),
        (SMTP, "Actual (send through an SMTP server)"),
    ]

    mode = models.CharField(
        max_length=10,
        choices=MODE_CHOICES,
        default=CONSOLE,
        help_text="Console keeps development quiet. Actual needs the server details below.",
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

    class Meta:
        verbose_name = "email settings"
        verbose_name_plural = "email settings"

    def __str__(self):
        return f"Email settings ({self.get_mode_display()})"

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

    def record_failure(self, error):
        """Keep the backoff the attempt already set; only give up once the attempts run out."""
        self.last_error = str(error)[:2000]
        if not self.can_retry:
            self.status = self.FAILED
        self.save(update_fields=["last_error", "status", "updated_at"])
