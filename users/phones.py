"""Country phone-number rules for the storefront forms.

The default country follows the site's currency: BDT means Bangladesh (+880, 11
local digits), AUD means Australia (+61, 9 local digits). ``SiteSetting.currency`` is what decides the country.
"""

from dataclasses import dataclass

from django import forms
from django.apps import apps
from django.core.exceptions import ValidationError


@dataclass(frozen=True)
class PhoneRule:
    country: str
    name: str
    calling_code: str
    trunk: str
    local_digits: int
    example_local: str

    @property
    def example(self):
        # The number as a local person would type it, because that is what the site accepts.
        return f"{self.trunk}{self.example_local}"


# A currency maps to one default country. The currency field only offers BDT and AUD, so a
# third rule is not needed here.
RULES = {
    "BDT": PhoneRule(
        country="BD",
        name="Bangladesh",
        calling_code="880",
        trunk="0",
        local_digits=11,
        example_local="1712345678",
    ),
    "AUD": PhoneRule(
        country="AU",
        name="Australia",
        calling_code="61",
        trunk="0",
        local_digits=9,
        example_local="412345678",
    ),
}


def rule_for_currency(code):
    return RULES.get(code, RULES["AUD"])


def current_rule():
    """The rule for the currency the site is set to right now."""
    site_setting = apps.get_model("siteconfig", "SiteSetting")
    return rule_for_currency(site_setting.get_solo().currency)


def normalize_phone(raw, rule):
    """Return a phone number as plain local digits, or raise ValidationError.

    Accepts the everyday ways people type a number: spaces, dashes, a leading +country
    code, or the local trunk prefix. Anything else is rejected so the number that lands in
    the database is one the shop can actually read and dial.
    """
    raw = (raw or "").strip()
    if not raw:
        return ""
    if not all(ch in "0123456789+ -()" for ch in raw):
        raise ValidationError(f"Use digits only, for example {rule.example}.")
    compact = raw.replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if compact.count("+") > 1 or ("+" in compact and not compact.startswith("+")):
        raise ValidationError(f"Enter a valid {rule.name} mobile number, for example {rule.example}.")
    digits = compact.lstrip("+")

    if digits.startswith(rule.calling_code):
        local = digits[len(rule.calling_code) :]
    elif digits.startswith(rule.trunk):
        local = digits
    elif len(digits) == rule.local_digits - len(rule.trunk):
        # Local number typed without its trunk 0.
        local = f"{rule.trunk}{digits}"
    else:
        local = digits

    expected = rule.local_digits
    if not local.isdigit() or len(local) != expected:
        raise ValidationError(
            f"Enter a valid {rule.name} mobile number: {expected} digits, for example {rule.example}."
        )
    if not local.startswith(rule.trunk):
        raise ValidationError(f"{rule.name} numbers start with {rule.trunk}, for example {rule.example}.")
    return local


class PhoneRuleMixin:
    """Binds a form's ``phone`` field to the current country's rule.

    Must be listed before the Django form base so this clean_phone() wins.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.phone_rule = current_rule()
        field = self.fields.get("phone")
        if field is None:
            return
        field.label = "Phone number"
        field.widget.attrs.update(
            {
                "placeholder": self.phone_rule.example,
                "inputmode": "tel",
                "autocomplete": "tel",
            }
        )
        field.help_text = (
            f"{self.phone_rule.name} number, {self.phone_rule.local_digits} digits "
            f"(e.g. {self.phone_rule.example})."
        )

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data.get("phone"), self.phone_rule)
        # The number is the account's only real-world handle, so one person should not be able
        # to sit behind two different emails with it.
        taken = self._phone_owner(phone)
        if taken is not None:
            raise ValidationError(
                f"This number is already on the account saved as {taken.email}. "
                "Sign in to that account, or use a different number.",
                code="phone_taken",
            )
        return phone

    def _phone_owner(self, phone):
        # A field dropped from the form must not open the gate by accident.
        if not phone or "phone" not in self.fields:
            return None
        from .models import User

        others = User.objects.filter(phone=phone)
        # The profile form edits an existing row, so the row being edited is not "someone else".
        myself = getattr(self, "instance", None)
        if myself is not None and myself.pk:
            others = others.exclude(pk=myself.pk)
        return others.order_by("email").first()
