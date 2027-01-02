from django.contrib import admin
from solo.admin import SingletonModelAdmin

from .forms import PaymentSettingAdminForm
from .models import PaymentSetting, SquareTransaction, Transaction


@admin.register(PaymentSetting)
class PaymentSettingAdmin(SingletonModelAdmin):
    form = PaymentSettingAdminForm
    fieldsets = (
        (
            "Enabled payment methods",
            {
                "fields": ("cash_enabled", "square_enabled"),
                "description": (
                    "Choose which methods customers can pick at checkout. Square is only offered "
                    "when it is enabled and the active environment has all three credentials."
                ),
            },
        ),
        (
            "Square environment",
            {
                "fields": ("square_environment",),
                "description": "Switch between sandbox and live credentials/API without redeploying.",
            },
        ),
        (
            "Square sandbox credentials",
            {
                "fields": (
                    "square_sandbox_application_id",
                    "square_sandbox_access_token",
                    "square_sandbox_location_id",
                ),
                "description": (
                    "From Square Developer Dashboard -> your app -> Sandbox. Leave a field blank "
                    "to fall back to the matching SQUARE_SANDBOX_* environment variable."
                ),
            },
        ),
        (
            "Square live credentials",
            {
                "fields": (
                    "square_live_application_id",
                    "square_live_access_token",
                    "square_live_location_id",
                ),
                "description": (
                    "From Square Developer Dashboard -> your app -> Production. Leave a field blank "
                    "to fall back to the matching SQUARE_LIVE_* environment variable. Live charges "
                    "are real money."
                ),
            },
        ),
    )


class SquareTransactionInline(admin.StackedInline):
    model = SquareTransaction
    extra = 0
    can_delete = False
    readonly_fields = (
        "environment",
        "idempotency_key",
        "square_payment_id",
        "square_order_id",
        "location_id",
        "status",
        "card_brand",
        "card_last4",
        "receipt_url",
        "raw_response",
        "created_at",
        "updated_at",
    )
    fields = readonly_fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = (
        "reference",
        "order",
        "provider",
        "status",
        "amount",
        "currency",
        "provider_reference",
        "created_at",
    )
    list_filter = ("provider", "status", "currency", "created_at")
    search_fields = ("reference", "provider_reference", "order__reference", "order__phone")
    readonly_fields = (
        "reference",
        "order",
        "provider",
        "status",
        "amount",
        "currency",
        "provider_reference",
        "created_at",
        "updated_at",
    )
    inlines = (SquareTransactionInline,)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
