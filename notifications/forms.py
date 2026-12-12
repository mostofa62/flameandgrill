from django import forms
from django.core.exceptions import ValidationError

from .models import EmailSetting, ProviderConfig

SECRET_FIELDS = ("api_key", "api_secret", "api_token", "smtp_password", "webhook_secret")

# Secret boxes are intentionally blank (write-only: values are never rendered
# back). autocomplete="new-password" stops browsers/password managers from
# autofilling a previously saved login password into them — which would
# otherwise silently overwrite the real credential on an unrelated save.
SECRET_WIDGET_ATTRS = {
    "autocomplete": "new-password",
    "data-lpignore": "true",
    "data-1p-ignore": "true",
}


def secret_widget(help_text):
    return forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False, attrs=dict(SECRET_WIDGET_ATTRS)),
        help_text=help_text,
    )


def _apply_secret_clean(cleaned, names, add_error):
    """Blank = keep saved value; ticked clear box = remove it; typed = replace it."""
    for name in names:
        clear_name = f"clear_{name}"
        if cleaned.pop(clear_name, False):
            if cleaned.get(name):
                add_error(clear_name, "Leave the value box empty when clearing, or uncheck this to save the new value.")
            else:
                # Keep "" in cleaned_data so the save explicitly clears the column
                # (environment fallback may still apply afterwards).
                cleaned[name] = ""
        elif not cleaned.get(name):
            # Absent from cleaned_data means the saved row keeps whatever it holds.
            cleaned.pop(name, None)


class EmailSettingForm(forms.ModelForm):
    """Keeps the SMTP secret write-only: the box is for setting a password, never for showing one."""

    password = secret_widget("Leave empty to keep the password already stored. Tick 'Clear saved SMTP password' to remove it.")
    clear_password = forms.BooleanField(
        required=False,
        label="Clear saved SMTP password",
        help_text="Removes the stored password (SMTP then needs a new one entered above).",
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
        _apply_secret_clean(cleaned, ["password"], self.add_error)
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
    """All credentials write-only: blank keeps the stored value, never renders it.

    Each secret also has a 'Clear saved …' checkbox: the supported way to
    reset a credential (after clearing, the environment fallback applies if
    set). The admin shows a Credential state line (saved / environment /
    not set) because the boxes themselves are always blank by design.
    """

    _keep_help = "Leave empty to keep the saved value (or the environment fallback). Tick its Clear box below the field to remove it."
    api_key = secret_widget(_keep_help)
    api_secret = secret_widget(_keep_help)
    api_token = secret_widget(_keep_help)
    smtp_password = secret_widget("Leave empty to keep the saved value. Tick 'Clear saved SMTP password' to remove it.")
    webhook_secret = secret_widget("Leave empty to keep the saved value. See EMAIL_SYSTEM.md per provider. Tick 'Clear saved webhook secret' to remove it.")

    clear_api_key = forms.BooleanField(required=False, label="Clear saved API key / client ID")
    clear_api_secret = forms.BooleanField(required=False, label="Clear saved API secret / client secret")
    clear_api_token = forms.BooleanField(required=False, label="Clear saved API token / refresh token")
    clear_smtp_password = forms.BooleanField(required=False, label="Clear saved SMTP password")
    clear_webhook_secret = forms.BooleanField(required=False, label="Clear saved webhook secret")

    class Meta:
        model = ProviderConfig
        fields = "__all__"

    def clean(self):
        cleaned = super().clean()
        _apply_secret_clean(cleaned, SECRET_FIELDS, self.add_error)
        if cleaned.get("smtp_use_tls") and cleaned.get("smtp_use_ssl"):
            self.add_error("smtp_use_ssl", "Choose one: STARTTLS or implicit SSL, not both.")
        return cleaned


def _provider_label(provider):
    state = "enabled" if provider.enabled else "disabled"
    valid, _message = provider.validate_configuration()
    config = "config valid" if valid else "config incomplete"
    return f"{provider.get_kind_display()} — {state}, {provider.get_health_status_display()}, {config}"


class ProviderChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return _provider_label(obj)


class EmailTestForm(forms.Form):
    """Compose-and-send test mail through one chosen provider (bypasses strategy).

    Any provider row can be picked — including a disabled one, for a direct
    pre-flight test before enabling it. The send is recorded as a normal
    test delivery with attempt history and counts against that provider's
    internal quota like any other submission.
    """

    PRESETS = [
        ("none", "Blank (type your own)"),
        ("plain", "Plain-text sample"),
        ("html", "HTML sample"),
    ]

    provider = ProviderChoiceField(
        queryset=ProviderConfig.objects.none(),
        help_text="Disabled/incomplete providers can still be test-sent directly; strategy routing is bypassed.",
    )
    recipient = forms.EmailField(widget=forms.EmailInput(attrs={"placeholder": "you@example.com"}))
    cc = forms.CharField(
        required=False,
        help_text="Optional, comma-separated addresses.",
        widget=forms.TextInput(attrs={"placeholder": "cc@example.com"}),
    )
    bcc = forms.CharField(
        required=False,
        help_text="Optional, comma-separated addresses.",
        widget=forms.TextInput(attrs={"placeholder": "bcc@example.com"}),
    )
    subject = forms.CharField(
        initial="Test email from Flame & Grill admin",
        widget=forms.TextInput(attrs={"placeholder": "Subject line"}),
    )
    preset = forms.ChoiceField(choices=PRESETS, required=False, initial="none")
    text_body = forms.CharField(
        label="Plain-text body",
        required=False,
        widget=forms.Textarea(attrs={"rows": 7, "placeholder": "Plain-text version of the test email…"}),
    )
    html_body = forms.CharField(
        label="HTML body (optional)",
        required=False,
        help_text="Leave empty for a plain-text-only email. Paste full HTML to test the HTML part.",
        widget=forms.Textarea(attrs={"rows": 9, "placeholder": "<p>Hello from the Flame & Grill test sender…</p>"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["provider"].queryset = ProviderConfig.objects.order_by("priority", "kind")

    def _clean_address_list(self, field_name):
        raw = self.cleaned_data.get(field_name) or ""
        values = [part.strip() for part in raw.replace(";", ",").split(",") if part.strip()]
        for value in values:
            if "@" not in value:
                raise ValidationError(f"'{value}' does not look like an email address.")
        return values

    def clean_cc(self):
        return self._clean_address_list("cc")

    def clean_bcc(self):
        return self._clean_address_list("bcc")

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("text_body") or "").strip() and not (cleaned.get("html_body") or "").strip():
            if cleaned.get("preset") in (None, "", "none"):
                self.add_error("text_body", "Write a plain-text or HTML body (or pick a preset).")
        return cleaned
