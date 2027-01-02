from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.forms import UserChangeForm as BaseUserChangeForm
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError

from otp.models import OtpSetting
from otp.services import check_change_password_code

from .models import User
from .phones import PhoneRuleMixin, current_rule

TEXT_INPUT = forms.TextInput(attrs={"class": "input"})
PASSWORD_INPUT = {"class": "input", "autocomplete": "new-password"}


def sign_in_placeholder():
    return f"you@example.com or {current_rule().example}"


class StyledAuthenticationForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Email or phone"
        self.fields["username"].widget = forms.TextInput(
            attrs={"class": "input", "placeholder": sign_in_placeholder(), "autofocus": True}
        )
        self.fields["password"].widget = forms.PasswordInput(attrs={"class": "input"})


class AdminSignInForm(AdminAuthenticationForm):
    """The admin sign-in box, worded and hinted the same way as the storefront one."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["username"]
        field.label = "Email or phone"
        field.help_text = "Use the email or phone number saved on your account."
        field.widget.attrs["placeholder"] = sign_in_placeholder()


class UserCreateForm(PhoneRuleMixin, UserCreationForm):
    """Admin/staff user creation form with role selection."""

    ROLE_CHOICES = (
        ("", "No role (plain user)"),
        ("customer", "Customer"),
        ("manager", "Customer manager"),
    )
    account_role = forms.ChoiceField(choices=ROLE_CHOICES, required=False, label="Role / group")

    class Meta:
        model = User
        fields = ("full_name", "email", "phone", "is_staff", "is_active")
        widgets = {
            "full_name": TEXT_INPUT,
            "email": forms.EmailInput(attrs={"class": "input", "placeholder": "you@example.com"}),
            "phone": forms.TextInput(attrs={"class": "input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, placeholder in (
            ("password1", "Choose a password"),
            ("password2", "Type it again"),
        ):
            self.fields[name].widget.attrs.update(PASSWORD_INPUT | {"placeholder": placeholder})

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("account_role") == "manager":
            cleaned["is_staff"] = True
        return cleaned


class RegisterForm(PhoneRuleMixin, UserCreationForm):
    """Public storefront sign-up form."""

    class Meta:
        model = User
        fields = ("full_name", "email", "phone")
        widgets = {
            "full_name": TEXT_INPUT,
            "email": forms.EmailInput(attrs={"class": "input", "placeholder": "you@example.com"}),
            "phone": forms.TextInput(attrs={"class": "input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, placeholder in (
            ("password1", "Choose a password"),
            ("password2", "Type it again"),
        ):
            self.fields[name].widget.attrs.update(PASSWORD_INPUT | {"placeholder": placeholder})
        self.claiming = None

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        existing = User.objects.filter(email=email).first() if email else None
        if existing is None or existing.is_provisional:
            self.claiming = existing
            return email
        raise ValidationError(
            "An account already uses this address. Sign in instead, or reset its password.",
            code="email_taken",
        )

    def clean(self):
        cleaned = super().clean()
        if self.claiming is not None and not self.errors:
            self.instance = self.claiming
        return cleaned


class UserChangeForm(BaseUserChangeForm):
    class Meta(BaseUserChangeForm.Meta):
        model = User


class ProfileForm(PhoneRuleMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ("full_name", "email", "phone")
        widgets = {
            "full_name": TEXT_INPUT,
            "email": forms.EmailInput(attrs={"class": "input", "autocomplete": "email"}),
            "phone": forms.TextInput(attrs={"class": "input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].help_text = "This is what you sign in with."

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        taken = User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).first()
        if taken is not None:
            raise ValidationError(
                f"That address belongs to the account saved as {taken.email}.",
                code="email_taken",
            )
        return email


class SetupSuperUserForm(PhoneRuleMixin, UserCreationForm):
    """One-time form used only before any superuser exists."""

    class Meta:
        model = User
        fields = ("full_name", "email", "phone")
        widgets = {
            "full_name": forms.TextInput(attrs={"class": "input", "placeholder": "Owner name", "autofocus": True}),
            "email": forms.EmailInput(attrs={"class": "input", "placeholder": "owner@example.com"}),
            "phone": forms.TextInput(attrs={"class": "input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, placeholder in (
            ("password1", "Choose a strong password"),
            ("password2", "Type it again"),
        ):
            self.fields[name].widget.attrs.update(PASSWORD_INPUT | {"placeholder": placeholder})

    def save(self, commit=True):
        user = super().save(commit=False)
        user.is_staff = True
        user.is_superuser = True
        user.is_active = True
        if commit:
            user.save()
        return user


class StorefrontPasswordChangeForm(SetPasswordForm):
    """Set a new password, optionally requiring an emailed OTP code."""

    def __init__(self, user, *args, require_code=True, **kwargs):
        self.require_code = require_code
        super().__init__(user, *args, **kwargs)
        for name, placeholder in (
            ("new_password1", "Choose a password"),
            ("new_password2", "Type it again"),
        ):
            self.fields[name].widget.attrs.update(PASSWORD_INPUT | {"placeholder": placeholder})
        if not require_code:
            return
        length = OtpSetting.get_solo().code_length
        self.fields["code"] = forms.CharField(
            label="Code from your email",
            max_length=length,
            widget=forms.TextInput(
                attrs={
                    "class": "input",
                    "inputmode": "numeric",
                    "autocomplete": "one-time-code",
                    "placeholder": f"{length} digits",
                }
            ),
        )
        self.order_fields(["code", "new_password1", "new_password2"])

    def clean(self):
        cleaned = super().clean()
        code = (cleaned.get("code") or "").strip()
        passwords_ok = not (self.has_error("new_password1") or self.has_error("new_password2"))
        if self.require_code and code and passwords_ok:
            message = check_change_password_code(self.user, code)
            if message:
                self.add_error("code", message)
        return cleaned
