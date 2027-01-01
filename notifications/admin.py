from django.contrib import admin
from solo.admin import SingletonModelAdmin

from .forms import EmailSettingForm
from .models import EmailSetting


@admin.register(EmailSetting)
class EmailSettingAdmin(SingletonModelAdmin):
    """The one place mail is configured: transport switch plus its credentials."""

    form = EmailSettingForm
    readonly_fields = ("password_state", "google_secret_state", "google_token_state")
    fieldsets = (
        ("Delivery", {"fields": ("mode",)}),
        ("Sender", {"fields": ("from_address",)}),
        (
            "Google Gmail API (HTTPS)",
            {
                "fields": (
                    "google_client_id",
                    "google_client_secret",
                    "google_refresh_token",
                    "google_secret_state",
                    "google_token_state",
                ),
                "description": (
                    "Gmail API works on Render because it uses HTTPS (port 443). "
                    "Create OAuth client credentials in Google Cloud Console, enable the Gmail API, "
                    "and generate a refresh token for the sending mailbox."
                ),
            },
        ),
        (
            "SMTP server",
            {
                "fields": (
                    "host",
                    "port",
                    "username",
                    "password",
                    "password_state",
                    "use_tls",
                    "use_ssl",
                )
            },
        ),
    )

    @admin.display(description="Client secret in the database")
    def google_secret_state(self, obj):
        return "Saved" if obj.google_secret_is_set else "Not saved yet"

    @admin.display(description="Refresh token in the database")
    def google_token_state(self, obj):
        return "Saved" if obj.google_token_is_set else "Not saved yet"

    @admin.display(description="Password in the database")
    def password_state(self, obj):
        return "Saved" if obj.password_is_set else "Not saved yet"
