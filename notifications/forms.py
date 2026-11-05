from django import forms

from .models import EmailSetting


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
                self.add_error("password", "No password saved yet, so nothing could log in.")
        if cleaned.get("use_tls") and cleaned.get("use_ssl"):
            self.add_error("use_ssl", "Choose one: STARTTLS or implicit SSL, not both.")
        return cleaned
