from django.contrib import admin
from solo.admin import SingletonModelAdmin

from .forms import EmailSettingForm
from .models import EmailSetting, Notification
from .sending import send_notification


@admin.register(EmailSetting)
class EmailSettingAdmin(SingletonModelAdmin):
    """The one place mail is configured: a mode switch plus the server it would dial."""

    form = EmailSettingForm
    readonly_fields = ("password_state",)
    fieldsets = (
        ("Delivery", {"fields": ("mode",)}),
        ("Sender", {"fields": ("from_address",)}),
        (
            "SMTP server",
            {
                "fields": (
                    "host",
                    "port",
                    "username",
                    "password",
                    "password_state",
                    "use_tls",
                    "use_ssl",
                )
            },
        ),
    )

    @admin.display(description="Password in the database")
    def password_state(self, obj):
        return "Saved" if obj.password_is_set else "Not saved yet"


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    """Notification records: sent, pending, or failed."""

    list_display = (
        "recipient",
        "channel",
        "order",
        "status",
        "tries",
        "next_attempt_at",
        "sent_at",
        "created_at",
    )
    list_filter = ("channel", "status", "created_at")
    search_fields = ("recipient", "subject", "order__reference")
    date_hierarchy = "created_at"
    readonly_fields = ("attempts", "last_error", "sent_at", "created_at", "updated_at")
    actions = ("resend",)

    @admin.display(description="Tries")
    def tries(self, obj):
        return f"{obj.attempts}/{obj.max_attempts}"

    @admin.action(description="Send these messages again now")
    def resend(self, request, queryset):
        sent = 0
        for notification in queryset:
            notification.status = Notification.PENDING
            notification.attempts = 0
            notification.last_error = ""
            notification.mark_attempted()
            try:
                send_notification(notification)
                notification.mark_sent()
                sent += 1
            except Exception as exc:
                notification.record_failure(exc)
        self.message_user(request, f"{sent} of {queryset.count()} message(s) sent.")
