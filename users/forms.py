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

from .models import OtpSetting, User
from .otp import check_change_password_code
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


class ProfileForm(PhoneRuleMixin, forms.ModelForm):
    """What a customer changes about themselves: name, sign-in address and phone.

    The same three fields sign-up asks for, so nothing new is learned here about what an
    account is made of.
    """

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
        self.fields["email"].help_text = "This is what you sign in with, and where order emails go."

    def clean_email(self):
        # This address is the login name, so it has to stay free - checked case-insensitively,
        # because User.save lowercases it and two people typing the same address differently
        # would otherwise both get in. Saving over yourself is not a clash.
        email = (self.cleaned_data.get("email") or "").strip().lower()
        taken = User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).first()
        if taken is not None:
            raise ValidationError(
                f"That address belongs to the account saved as {taken.email}.",
                code="email_taken",
            )
        return email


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
        # trace in the ledger and nothing in the application log. The templates still decide
        # what the customer reads; from here the row and the queue handle the delivery, and a failed send
        # is retried by the scheduled sweep like every other notification. The HTML rendering
        # (when a view supplies one) is stored on the delivery alongside the text body, so
        # API providers receive both parts; the token inside is never logged.
        subject = "".join(render_to_string(subject_template_name, context).splitlines()).strip()
        body = render_to_string(email_template_name, context)
        html_body = render_to_string(html_email_template_name, context) if html_email_template_name else ""
        queue_password_reset(to_email, subject, body, html_body=html_body)


class SetNewPasswordForm(SetPasswordForm):
    """The claim-your-account step, styled like the rest of the storefront."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, placeholder in (
            ("new_password1", "Choose a password"),
            ("new_password2", "Type it again"),
        ):
            self.fields[name].widget.attrs.update(PASSWORD_INPUT | {"placeholder": placeholder})


class SetupSuperUserForm(PhoneRuleMixin, UserCreationForm):
    """One-time form used only before any superuser exists.

    Render's free plan has no shell, so the first admin account can be created from the
    browser when the database has no superuser yet. The view refuses this form once a
    superuser exists.
    """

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
    """The new password, plus the code the email carried whenever the site asks for one.

    Deliberately not ``PasswordChangeForm``: the code is what replaced the old password, so
    asking for that too would undo the point. ``SetPasswordForm`` still brings the validators
    and the check that the two new entries match.
    """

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
        # A code is only worth checking once the new passwords are usable: they are validated on
        # the confirmation field, a code works exactly once, and a mistyped password should not
        # burn either an attempt or the code itself. An empty box is the field's own required
        # error and costs nothing either.
        passwords_ok = not (self.has_error("new_password1") or self.has_error("new_password2"))
        if self.require_code and code and passwords_ok:
            message = check_change_password_code(self.user, code)
            if message:
                self.add_error("code", message)
        return cleaned
