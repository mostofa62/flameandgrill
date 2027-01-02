from django.contrib import admin
from solo.admin import SingletonModelAdmin

from .forms import SiteSettingForm
from .models import SiteSetting


@admin.register(SiteSetting)
class SiteSettingAdmin(SingletonModelAdmin):
    form = SiteSettingForm
    fieldsets = (
        ("Branding", {"fields": ("site_name", "tagline")}),
        ("Contact", {"fields": ("contact_phone", "contact_email", "address")}),
        (
            "Footer markup",
            {
                "fields": ("footer_markup",),
                "description": "Custom footer HTML/markup edited in a syntax-highlighted code editor. Use for contact details, social links, or short notes.",
            },
        ),
        (
            "Opening hours (JSON)",
            {
                "fields": ("opening_hours",),
                "description": (
                    "Pick 'Same hours every day' or set each weekday in the Visual editor, "
                    "or switch to JSON code to edit the stored JSON directly. "
                    'Use 24-hour times like "11:00".'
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
