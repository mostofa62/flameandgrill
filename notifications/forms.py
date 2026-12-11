from django import forms

from .models import EmailSetting, ProviderConfig

SECRET_FIELDS = ("api_key", "api_secret", "api_token", "smtp_password", "webhook_secret")


class EmailSettingForm(forms.ModelForm):
    """Keeps the SMTP secret write-only: the box is for setting a password, never for showing one."""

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
            "host": forms.TextInput(attrs={"placeholder": "smtp.example.com"}),
            "username": forms.TextInput(attrs={"placeholder": "the same address, usually"}),
        }

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("password"):
            # Absent from cleaned_data means the saved row keeps whatever it already holds.
            cleaned.pop("password", None)
        if cleaned.get("mode") == EmailSetting.SMTP:
            for name in ("from_address", "host", "username"):
                if not cleaned.get(name):
                    self.add_error(name, "Required when mail is sent through an SMTP server.")
            if not self.instance.password and not cleaned.get("password"):
                # Only required on the legacy path: SMTP provider rows are configured separately.
                if not ProviderConfig.objects.filter(kind=ProviderConfig.SMTP, enabled=True).exists():
                    self.add_error("password", "No password saved yet, so nothing could log in.")
        if cleaned.get("use_tls") and cleaned.get("use_ssl"):
            self.add_error("use_ssl", "Choose one: STARTTLS or implicit SSL, not both.")
        if cleaned.get("strategy") == EmailSetting.SINGLE and cleaned.get("single_provider"):
            provider = cleaned["single_provider"]
            if not provider.enabled:
                self.add_error(
                    "single_provider",
                    "The single provider must be enabled; enable it here or clear this field.",
                )
        return cleaned


class ProviderConfigForm(forms.ModelForm):
    """All credentials write-only: blank keeps the stored value, never renders it."""

    api_key = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave empty to keep the stored value (or the environment fallback).",
    )
    api_secret = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave empty to keep the stored value (or the environment fallback).",
    )
    api_token = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave empty to keep the stored value (or the environment fallback).",
    )
    smtp_password = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave empty to keep the stored value.",
    )
    webhook_secret = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave empty to keep the stored value. See EMAIL_SYSTEM.md per provider.",
    )

    class Meta:
        model = ProviderConfig
        fields = "__all__"

    def clean(self):
        cleaned = super().clean()
        for name in SECRET_FIELDS:
            if not cleaned.get(name):
                # Absent means "keep what is saved" (same pattern as the SMTP password).
                cleaned.pop(name, None)
        if cleaned.get("smtp_use_tls") and cleaned.get("smtp_use_ssl"):
            self.add_error("smtp_use_ssl", "Choose one: STARTTLS or implicit SSL, not both.")
        return cleaned
