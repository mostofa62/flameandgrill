from django.contrib import admin
from django.utils import timezone
from solo.admin import SingletonModelAdmin

from .forms import EmailSettingForm
from .models import EmailSetting, Notification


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
    """The ledger of what the site owes its customers: sent, waiting, or given up - and why."""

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

    @admin.action(description="Put these back in the queue with a fresh set of attempts")
    def resend(self, request, queryset):
        # Making the rows due is enough - the sweep that Beat runs finds them within the next
        # interval, so this does not depend on reaching the broker from the admin's process.
        queued = queryset.update(
            status=Notification.PENDING,
            attempts=0,
            last_error="",
            next_attempt_at=timezone.now(),
        )
        self.message_user(request, f"{queued} message(s) queued for the next sweep.")
