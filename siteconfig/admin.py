from django.contrib import admin
from solo.admin import SingletonModelAdmin

from .models import SiteSetting


@admin.register(SiteSetting)
class SiteSettingAdmin(SingletonModelAdmin):
    fieldsets = (
        ("Branding", {"fields": ("site_name", "tagline")}),
        ("Contact", {"fields": ("contact_phone", "contact_email", "address")}),
        (
            "Footer markup",
            {
                "fields": ("footer_markup",),
                "description": "Custom footer HTML/markup. Use for contact details, social links, or short notes.",
            },
        ),
        (
            "Opening hours (JSON)",
            {
                "fields": ("opening_hours",),
                "description": (
                    "Store opening hours as JSON. Example everyday: "
                    '{"mode":"everyday","everyday":{"open":"11:00","close":"23:00","closed":false}}. '
                    'For day-wise use mode "daywise" and fill the "days" object.'
                ),
            },
        ),
        ("Pricing", {"fields": ("currency",)}),
        (
            "Order history page",
            {
                "fields": ("order_page_sizes", "order_page_default_size"),
                "description": "The batch sizes the customer can choose on their My orders page.",
            },
        ),
    )
