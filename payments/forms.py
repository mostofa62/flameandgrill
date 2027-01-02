from django import forms

from .models import PaymentSetting


class PaymentSettingAdminForm(forms.ModelForm):
    class Meta:
        model = PaymentSetting
        fields = "__all__"
        widgets = {
            "square_sandbox_access_token": forms.PasswordInput(
                render_value=True, attrs={"autocomplete": "off", "size": 60}
            ),
            "square_live_access_token": forms.PasswordInput(
                render_value=True, attrs={"autocomplete": "off", "size": 60}
            ),
        }
