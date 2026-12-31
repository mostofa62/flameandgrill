from django.contrib import admin
from django.templatetags.static import static
from django.utils.html import format_html
from solo.admin import SingletonModelAdmin

from .models import Category, Food, Order, OrderItem, SiteSetting


@admin.register(SiteSetting)
class SiteSettingAdmin(SingletonModelAdmin):
    fieldsets = (
        ("Branding", {"fields": ("site_name", "tagline", "opening_hours")}),
        ("Pricing", {"fields": ("currency",)}),
        (
            "Order history page",
            {
                "fields": ("order_page_sizes", "order_page_default_size"),
                "description": "The batch sizes the customer can choose on their My orders page.",
            },
        ),
    )


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    fields = ("food", "food_name", "quantity", "unit_price")
    readonly_fields = ("food_name", "unit_price")


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "food_count", "is_active", "sort_order")
    list_filter = ("is_active",)
    search_fields = ("name", "description")
    prepopulated_fields = {"slug": ("name",)}

    @admin.display(description="Dishes")
    def food_count(self, obj):
        return obj.foods.count()


@admin.register(Food)
class FoodAdmin(admin.ModelAdmin):
    list_display = ("thumb", "name", "category", "price", "serving_note", "is_available", "is_popular")
    list_filter = ("is_available", "is_popular", "category")
    search_fields = ("name", "description", "serving_note")
    list_display_links = ("name",)
    prepopulated_fields = {"slug": ("name",)}

    @admin.display(description="Photo")
    def thumb(self, obj):
        # A dish with no photo still needs a row that reads as "missing picture" rather than
        # an empty cell, so the logo fills in and the placeholder class styles it apart.
        src = obj.thumbnail_url or static("images/logo.svg")
        css = "dish-thumb" if obj.thumbnail_url else "dish-thumb dish-thumb-placeholder"
        return format_html('<img src="{}" alt="" class="{}">', src, css)


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        "reference",
        "full_name",
        "phone",
        "fulfillment_method",
        "arrival_minutes",
        "payment_method",
        "status",
        "item_count",
        "order_total",
        "created_at",
    )
    list_filter = ("status", "fulfillment_method", "payment_method", "created_at")
    search_fields = ("reference", "full_name", "email", "phone", "address")
    readonly_fields = ("reference", "created_at", "updated_at", "scheduled_arrival")
    inlines = (OrderItemInline,)
    fieldsets = (
        (None, {"fields": ("reference", "user", "status")}),
        ("Guest", {"fields": ("full_name", "email", "phone")}),
        (
            "How they get it",
            {
                "fields": (
                    "fulfillment_method",
                    "arrival_minutes",
                    "scheduled_arrival",
                    "address",
                    "payment_method",
                    "note",
                )
            },
        ),
        ("Timestamps", {"fields": ("created_at", "updated_at")}),
    )

    @admin.display(description="Items")
    def item_count(self, obj):
        return obj.total_quantity

    @admin.display(description="Total")
    def order_total(self, obj):
        return obj.subtotal
