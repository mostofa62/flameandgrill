from django.conf import settings
from django.db import models
from solo.models import SingletonModel


class EmailSetting(SingletonModel):
    """One-row mail configuration edited from the admin: how each message leaves.

    Three transports are supported:

    * ``console`` - writes messages to the server log (development);
    * ``gmail_api`` - sends through the Gmail API over HTTPS (port 443), which works on
      Render where outbound SMTP ports are blocked;
    * ``smtp`` - sends through a regular SMTP server (works on a VPS / paid plan).

    Google OAuth credentials can be entered here or supplied through environment variables
    (``GOOGLE_CLIENT_ID``, ``GOOGLE_CLIENT_SECRET``, ``GOOGLE_REFRESH_TOKEN``). Secrets are
    write-only in the admin: leaving the box blank keeps the previously saved value.
    """

    CONSOLE = "console"
    GMAIL_API = "gmail_api"
    SMTP = "smtp"
    MODE_CHOICES = [
        (CONSOLE, "Console (write to the server log, never really send)"),
        (GMAIL_API, "Google Gmail API (HTTPS - works on Render)"),
        (SMTP, "SMTP server (works on VPS / paid plans)"),
    ]

    mode = models.CharField(
        max_length=10,
        choices=MODE_CHOICES,
        default=CONSOLE,
        help_text="Use Google Gmail API on Render; SMTP is blocked there.",
    )
    from_address = models.EmailField(
        "from address",
        max_length=254,
        blank=True,
        help_text="The address customers see, and the Gmail account that sends the messages.",
    )

    # --- Gmail API (OAuth 2.0 refresh token) -------------------------------------------
    google_client_id = models.CharField(
        "Google OAuth client ID",
        max_length=255,
        blank=True,
        help_text=(
            "OAuth client ID (Web application) from Google Cloud Console -> "
            "APIs & Services -> Credentials."
        ),
    )
    google_client_secret = models.CharField(
        "Google OAuth client secret",
        max_length=255,
        blank=True,
        help_text="Write-only. Leave empty to keep the secret already stored, or set GOOGLE_CLIENT_SECRET in the environment.",
    )
    google_refresh_token = models.CharField(
        "Google OAuth refresh token",
        max_length=512,
        blank=True,
        help_text="Write-only. Leave empty to keep the token already stored, or set GOOGLE_REFRESH_TOKEN in the environment.",
    )

    # --- SMTP --------------------------------------------------------------------------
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
    def uses_gmail_api(self):
        return self.mode == self.GMAIL_API

    @property
    def uses_smtp(self):
        return self.mode == self.SMTP

    # Environment values take precedence when a secret was not entered in the admin, so
    # Docker/Render deployments can keep credentials out of the database if they prefer.
    @property
    def effective_client_id(self):
        return self.google_client_id or getattr(settings, "GOOGLE_CLIENT_ID", "")

    @property
    def effective_client_secret(self):
        return self.google_client_secret or getattr(settings, "GOOGLE_CLIENT_SECRET", "")

    @property
    def effective_refresh_token(self):
        return self.google_refresh_token or getattr(settings, "GOOGLE_REFRESH_TOKEN", "")

    @property
    def is_gmail_ready(self):
        return (
            self.uses_gmail_api
            and bool(
                self.from_address
                and self.effective_client_id
                and self.effective_client_secret
                and self.effective_refresh_token
            )
        )

    @property
    def is_smtp_ready(self):
        """SMTP needs a full set of details; a half-filled row is not something to dial."""
        return self.uses_smtp and bool(self.host and self.from_address and self.password)

    @property
    def password_is_set(self):
        return bool(self.password)

    @property
    def google_secret_is_set(self):
        return bool(self.effective_client_secret)

    @property
    def google_token_is_set(self):
        return bool(self.effective_refresh_token)
