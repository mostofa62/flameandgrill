from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.forms import UserChangeForm as BaseUserChangeForm
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError
from django.template.loader import render_to_string

from notifications.outbox import queue_password_reset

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


class RegisterForm(PhoneRuleMixin, UserCreationForm):
    """Sign-up is email-only: the address is the identity, and it has to be free to use."""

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
        # The password boxes come from UserCreationForm, so they are styled here rather than
        # declared - declaring them would move them above the name fields.
        for name, placeholder in (
            ("password1", "Choose a password"),
            ("password2", "Type it again"),
        ):
            self.fields[name].widget.attrs.update(PASSWORD_INPUT | {"placeholder": placeholder})
        self.claiming = None

    def clean_email(self):
        # Django's own uniqueness check would answer "this address exists" to a shopper whose
        # guest order already put it on file. Whether that is a wall or a door depends on what
        # is standing behind it: a real account, or the one the order left waiting.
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
            # Saving over the guest row instead of adding a second one is what keeps the orders
            # already placed under this address visible to the person who is claiming it.
            self.instance = self.claiming
        return cleaned


class UserChangeForm(BaseUserChangeForm):
    """Admin form for the email-only user: the password stays read-only there."""

    class Meta(BaseUserChangeForm.Meta):
        model = User


class PasswordResetRequestForm(PasswordResetForm):
    """Django's reset form ignores accounts with no password yet - ours are exactly those.

    A guest order creates the account before anyone has a password, so being unable to find it
    would leave the shopper with no way in except the original email.
    """

    email = forms.EmailField(
        label="Email address",
        max_length=254,
        widget=forms.EmailInput(
            attrs={"class": "input", "autocomplete": "email", "placeholder": "you@example.com"}
        ),
    )

    def get_users(self, email):
        wanted = (email or "").strip().casefold()
        field = User.get_email_field_name()
        candidates = User._default_manager.filter(**{f"{field}__iexact": email, "is_active": True})
        return [user for user in candidates if getattr(user, field).casefold() == wanted]

    def send_mail(
        self,
        subject_template_name,
        email_template_name,
        context,
        from_email,
        to_email,
        html_email_template_name=None,
    ):
        # Django's version posts the message before the response is rendered, which leaves no
        # trace in the ledger and nothing in the worker log. The templates still decide what the
        # customer reads; from here the row and the queue handle the delivery, and a failed send
        # is retried by Beat like every other notification. The row holds one text body, so an
        # html_email_template_name would have nowhere to go - no view here sets it.
        subject = "".join(render_to_string(subject_template_name, context).splitlines()).strip()
        body = render_to_string(email_template_name, context)
        queue_password_reset(to_email, subject, body)


class SetNewPasswordForm(SetPasswordForm):
    """The claim-your-account step, styled like the rest of the storefront."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, placeholder in (
            ("new_password1", "Choose a password"),
            ("new_password2", "Type it again"),
        ):
            self.fields[name].widget.attrs.update(PASSWORD_INPUT | {"placeholder": placeholder})

