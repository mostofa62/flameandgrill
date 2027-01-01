from django import forms

from .models import EmailSetting


class EmailSettingForm(forms.ModelForm):
    """Secrets are write-only: an empty box keeps whatever value is already stored."""

    google_client_secret = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave empty to keep the secret already stored, or set GOOGLE_CLIENT_SECRET.",
    )
    google_refresh_token = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave empty to keep the token already stored, or set GOOGLE_REFRESH_TOKEN.",
    )
    password = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave empty to keep the password already stored.",
    )

    class Meta:
        model = EmailSetting
        fields = "__all__"
        widgets = {
            "from_address": forms.EmailInput(attrs={"placeholder": "orders@example.com"}),
            "google_client_id": forms.TextInput(
                attrs={"placeholder": "123456789-xxxx.apps.googleusercontent.com"}
            ),
            "host": forms.TextInput(attrs={"placeholder": "smtp.example.com"}),
            "username": forms.TextInput(attrs={"placeholder": "the same address, usually"}),
        }

    def clean(self):
        cleaned = super().clean()
        for secret in ("google_client_secret", "google_refresh_token", "password"):
            if not cleaned.get(secret):
                # Absent from cleaned_data means the saved row keeps whatever it already holds.
                cleaned.pop(secret, None)

        mode = cleaned.get("mode")
        saved = self.instance

        if mode == EmailSetting.GMAIL_API:
            if not cleaned.get("from_address"):
                self.add_error("from_address", "Required for the Gmail API (this is the sender).")
            if not (cleaned.get("google_client_id") or saved.effective_client_id):
                self.add_error("google_client_id", "Required for the Gmail API.")
            if not (cleaned.get("google_client_secret") or saved.effective_client_secret):
                self.add_error("google_client_secret", "Required for the Gmail API.")
            if not (cleaned.get("google_refresh_token") or saved.effective_refresh_token):
                self.add_error("google_refresh_token", "Required for the Gmail API.")

        elif mode == EmailSetting.SMTP:
            for name in ("from_address", "host", "username"):
                if not cleaned.get(name):
                    self.add_error(name, "Required when mail is sent through an SMTP server.")
            if not saved.password and not cleaned.get("password"):
                self.add_error("password", "No password saved yet, so nothing could log in.")
            if cleaned.get("use_tls") and cleaned.get("use_ssl"):
                self.add_error("use_ssl", "Choose one: STARTTLS or implicit SSL, not both.")

        return cleaned
