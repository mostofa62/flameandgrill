"""Phone number rules for the two markets this site trades in.

``SiteSetting.currency`` is what decides the country — the same row that picks the ৳ or $
symbol also picks which mobile format sign-up and checkout accept, so switching the store to
Australia switches the phone validation with it.
"""

import re
from collections import namedtuple

from django.apps import apps
from django.core.exceptions import ValidationError

Rule = namedtuple("Rule", "country name example placeholder national hint")

RULES = {
    "BDT": Rule(
        country="880",
        name="Bangladeshi",
        example="01712345678",
        placeholder="01XXXXXXXXX",
        national=re.compile(r"^01[3-9]\d{8}$"),
        hint="A Bangladeshi mobile number, like 01712345678.",
    ),
    "AUD": Rule(
        country="61",
        name="Australian",
        example="0412345678",
        placeholder="04XXXXXXXX",
        national=re.compile(r"^0[2-9]\d{8}$"),
        hint="An Australian mobile number, like 0412 345 678.",
    ),
}

# 880 before 61, so a leading 880 is never read as a shorter code.
COUNTRY_CODES = sorted((rule.country for rule in RULES.values()), key=len, reverse=True)


def current_rule():
    """The rule for the currency the site is currently priced in."""
    site_setting = apps.get_model("foods", "SiteSetting")
    return RULES[site_setting.get_solo().currency]


def digits_only(value):
    return re.sub(r"\D", "", value or "")


def comparable_digits(value):
    """Bare subscriber digits, with the country code and trunk prefix dropped.

    01712345678, +880 1712 345678 and 8801712345678 all come out as 1712345678, so a number
    typed differently from how it was saved still matches. Sign-in uses this because the
    stored writing should not matter there.
    """
    typed = digits_only(value)
    for code in COUNTRY_CODES:
        for prefix in (f"00{code}", code):
            if typed.startswith(prefix) and len(typed) > len(prefix) + 6:
                return strip_trunk(typed[len(prefix):])
    return strip_trunk(typed)


def strip_trunk(digits):
    return digits.lstrip("0") or digits


def to_national(value, rule):
    """The number written the way this country writes it, or ``None`` if it is not one.

    Accepts the national form and the international form, with or without a ``+`` and with
    any spacing: ``+61412345678``, ``0061 412 345 678`` and ``0412 345 678`` are all the same
    Australian number and all come back as ``0412345678``.
    """
    digits = digits_only(value)
    if not digits:
        return None
    for prefix in (rule.country, f"00{rule.country}"):
        if digits.startswith(prefix) and len(digits) > len(prefix):
            digits = f"0{digits[len(prefix):]}"
            break
    return digits if rule.national.match(digits) else None


def validate_phone(value):
    """Return the number normalised for the site's country, or raise ``ValidationError``.

    Blank stays blank — whether a number is required is the field's business, not this one.
    """
    if not value or not str(value).strip():
        return ""
    rule = current_rule()
    national = to_national(value, rule)
    if national is None:
        raise ValidationError(
            f"Enter a valid {rule.name} mobile number, like {rule.example}.",
            code="invalid_phone",
        )
    return national


class PhoneRuleMixin:
    """Puts the site's current phone format on the form's phone field, and enforces it.

    Mixed into the storefront sign-up and checkout forms. Deliberately not a model validator:
    a manager who edits an order after the site switches currency should still be able to save
    the number the customer gave, not be blocked by a rule that arrived afterwards.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "phone" in self.fields:
            rule = current_rule()
            self.fields["phone"].widget.attrs["placeholder"] = rule.placeholder
            self.fields["phone"].help_text = rule.hint

    def clean_phone(self):
        return validate_phone(self.cleaned_data.get("phone"))
