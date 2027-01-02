import json

from django.core.exceptions import ValidationError
from django.db import models
from solo.models import SingletonModel


def default_opening_hours():
    return {
        "mode": "everyday",
        "everyday": {"open": "11:00", "close": "23:00", "closed": False},
        "days": {
            "monday": {"open": "11:00", "close": "23:00", "closed": False},
            "tuesday": {"open": "11:00", "close": "23:00", "closed": False},
            "wednesday": {"open": "11:00", "close": "23:00", "closed": False},
            "thursday": {"open": "11:00", "close": "23:00", "closed": False},
            "friday": {"open": "11:00", "close": "23:00", "closed": False},
            "saturday": {"open": "11:00", "close": "23:00", "closed": False},
            "sunday": {"open": "11:00", "close": "23:00", "closed": False},
        },
    }


class SiteSetting(SingletonModel):
    """Site-wide settings edited from admin."""

    BDT = "BDT"
    AUD = "AUD"
    CURRENCY_SYMBOLS = {BDT: "?", AUD: "$"}
    CURRENCY_CHOICES = [(BDT, "Bangladeshi taka (?)"), (AUD, "Australian dollar ($)")]
    MAX_PAGE_SIZE = 200

    site_name = models.CharField(max_length=120, default="Flame & Grill Smokehouse")
    tagline = models.CharField(
        max_length=200,
        default="Charcoal-grilled favourites, delivered while they're still sizzling.",
    )
    currency = models.CharField(
        max_length=3,
        choices=CURRENCY_CHOICES,
        default=AUD,
        help_text="Sets the price symbol and which country's mobile numbers the storefront accepts.",
    )
    contact_phone = models.CharField(max_length=50, blank=True)
    contact_email = models.EmailField(blank=True)
    address = models.CharField(max_length=255, blank=True)
    footer_markup = models.TextField(
        blank=True,
        default="",
        help_text="Optional footer HTML/markup shown on the storefront (contact, social links, notes).",
    )
    opening_hours = models.JSONField(default=default_opening_hours, blank=True)

    order_page_sizes = models.CharField(
        max_length=40,
        default="10, 25, 50",
        verbose_name="orders per page",
        help_text="Choices offered on the My orders page, comma-separated: 10, 25, 50.",
    )
    order_page_default_size = models.PositiveIntegerField(
        default=10,
        verbose_name="default orders per page",
        help_text="Default My orders page size. Must be one of the choices above.",
    )

    class Meta:
        db_table = "foods_sitesetting"
        verbose_name = "site setting"
        verbose_name_plural = "site settings"

    def __str__(self):
        return self.site_name

    @property
    def currency_symbol(self):
        return self.CURRENCY_SYMBOLS.get(self.currency, self.CURRENCY_SYMBOLS[self.AUD])

    def parsed_page_sizes(self):
        sizes = []
        for part in str(self.order_page_sizes).replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                size = int(part)
            except ValueError:
                continue
            if 1 <= size <= self.MAX_PAGE_SIZE and size not in sizes:
                sizes.append(size)
        return sorted(sizes)

    @property
    def page_sizes(self):
        return self.parsed_page_sizes() or [10]

    @property
    def default_page_size(self):
        sizes = self.page_sizes
        return self.order_page_default_size if self.order_page_default_size in sizes else sizes[0]

    def clean(self):
        errors = {}
        sizes = self.parsed_page_sizes()
        if not sizes:
            errors["order_page_sizes"] = "List at least one batch size, for example: 10, 25, 50."
        elif self.order_page_default_size not in sizes:
            errors["order_page_default_size"] = "Use one of the choices above: " + ", ".join(
                str(size) for size in sizes
            ) + "."
        if self.opening_hours in (None, ""):
            self.opening_hours = default_opening_hours()
        if not isinstance(self.opening_hours, dict):
            errors["opening_hours"] = "Opening hours must be a JSON object."
        if errors:
            raise ValidationError(errors)

    @property
    def opening_hours_display(self):
        data = self.opening_hours or default_opening_hours()
        if not isinstance(data, dict):
            return ""
        mode = data.get("mode", "everyday")
        if mode == "everyday":
            everyday = data.get("everyday") or {}
            if everyday.get("closed"):
                return "Closed"
            open_t = (everyday.get("open") or "").strip()
            close_t = (everyday.get("close") or "").strip()
            if open_t and close_t:
                return f"{open_t} - {close_t} daily"
            return ""
        days = data.get("days") or {}
        labels = [
            ("monday", "Mon"), ("tuesday", "Tue"), ("wednesday", "Wed"),
            ("thursday", "Thu"), ("friday", "Fri"), ("saturday", "Sat"), ("sunday", "Sun"),
        ]
        parts = []
        for key, label in labels:
            item = days.get(key) or {}
            if item.get("closed"):
                parts.append(f"{label}: Closed")
            else:
                open_t = (item.get("open") or "").strip()
                close_t = (item.get("close") or "").strip()
                if open_t and close_t:
                    parts.append(f"{label}: {open_t}-{close_t}")
        return "; ".join(parts)

    @property
    def opening_hours_summary(self):
        return self.opening_hours_display or "Hours not set"
