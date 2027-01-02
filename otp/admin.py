from django.contrib import admin
from solo.admin import SingletonModelAdmin

from .models import OtpChallenge, OtpSetting


@admin.register(OtpSetting)
class OtpSettingAdmin(SingletonModelAdmin):
    fieldsets = (
        ("Switch", {"fields": ("enabled",)}),
        ("The code", {"fields": ("code_length", "expires_minutes", "max_verify_attempts")}),
        ("Asking again", {"fields": ("resend_seconds", "max_sends_per_day")}),
    )


@admin.register(OtpChallenge)
class OtpChallengeAdmin(admin.ModelAdmin):
    list_display = ("user", "purpose", "created_at", "expires_at", "verify_attempts", "code_state", "consumed_at")
    list_filter = ("purpose",)
    search_fields = ("user__email",)
    date_hierarchy = "created_at"
    readonly_fields = (
        "user",
        "purpose",
        "code_hash",
        "expires_at",
        "verify_attempts",
        "consumed_at",
        "created_at",
    )

    @admin.display(description="State", ordering="consumed_at")
    def code_state(self, obj):
        return obj.state()

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
