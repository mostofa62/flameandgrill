from django.core.exceptions import ValidationError
from django.db import models
from solo.models import SingletonModel


class OrderSetting(SingletonModel):
    """Checkout/order-related settings managed from admin."""

    delivery_enabled = models.BooleanField(default=True, verbose_name="Enable delivery")
    takeaway_enabled = models.BooleanField(default=True, verbose_name="Enable takeaway")
    dine_in_enabled = models.BooleanField(default=True, verbose_name="Enable dine-in")

    class Meta:
        verbose_name = "order setting"
        verbose_name_plural = "order settings"

    def __str__(self):
        return "Order settings"

    def clean(self):
        if not any([self.delivery_enabled, self.takeaway_enabled, self.dine_in_enabled]):
            raise ValidationError("At least one fulfillment method must be enabled.")

    @property
    def enabled_fulfillment_methods(self):
        from foods.models import Order

        enabled = []
        if self.delivery_enabled:
            enabled.append(Order.DELIVERY)
        if self.takeaway_enabled:
            enabled.append(Order.TAKEAWAY)
        if self.dine_in_enabled:
            enabled.append(Order.DINE_IN)
        return enabled
