from django.contrib import admin
from solo.admin import SingletonModelAdmin

from .models import OrderSetting


@admin.register(OrderSetting)
class OrderSettingAdmin(SingletonModelAdmin):
    fieldsets = (
        (
            "Fulfillment methods",
            {
                "fields": ("delivery_enabled", "takeaway_enabled", "dine_in_enabled"),
                "description": "Control which fulfillment methods are available on checkout. At least one must stay enabled.",
            },
        ),
    )
