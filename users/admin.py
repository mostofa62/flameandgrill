from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.db.models import Count
from solo.admin import SingletonModelAdmin

from .forms import RegisterForm, UserChangeForm
from .models import Customer, CustomerManager, OtpChallenge, OtpSetting, User


@admin.register(User)
class CustomUserAdmin(BaseUserAdmin):
    form = UserChangeForm
    add_form = RegisterForm
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Personal", {"fields": ("full_name", "phone")}),
        (
            "Permissions",
            {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")},
        ),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("full_name", "email", "phone", "password1", "password2")}),
    )
    list_display = ("email", "full_name", "phone", "is_staff", "is_superuser")
    list_filter = ("is_staff", "is_superuser", "is_active", "groups")
    search_fields = ("email", "full_name", "phone")
    ordering = ("email",)
    filter_horizontal = ("groups", "user_permissions")


class GroupListAdmin(admin.ModelAdmin):
    """One group, one menu entry: the list is the same accounts, filtered by membership.

    These pages are lists only. Adding or editing an account belongs to the Users entry,
    and the field list deliberately leaves ``password`` out — a read-only page would
    otherwise print the hash for anyone who can view the list.
    """

    fields = ("email", "full_name", "phone", "is_staff", "is_active", "groups",
              "date_joined", "last_login")
    list_display = ("email", "full_name", "phone", "order_count", "date_joined")
    search_fields = ("email", "full_name", "phone")
    list_filter = ("is_active",)
    ordering = ("email",)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(groups__name=self.model.group_name)
            .annotate(order_count=Count("orders", distinct=True))
            .distinct()
        )

    @admin.display(description="Orders", ordering="order_count")
    def order_count(self, obj):
        return obj.order_count

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Customer)
class CustomerAdmin(GroupListAdmin):
    """Every shopper who signed up on the storefront; menu managers may read this list."""


@admin.register(CustomerManager)
class CustomerManagerAdmin(GroupListAdmin):
    """The staff accounts allowed to edit the menu."""


@admin.register(OtpSetting)
class OtpSettingAdmin(SingletonModelAdmin):
    """Whether a customer has to show an emailed code, and how strict asking for one is.

    Only the storefront reads this. Setting a password on an account from the Users list stays
    the plain admin form, and so does a staff member changing their own from the admin header.
    """

    fieldsets = (
        ("Switch", {"fields": ("enabled",)}),
        ("The code", {"fields": ("code_length", "expires_minutes", "max_verify_attempts")}),
        ("Asking again", {"fields": ("resend_seconds", "max_sends_per_day")}),
    )


@admin.register(OtpChallenge)
class OtpChallengeAdmin(admin.ModelAdmin):
    """The trail behind the codes: who asked, how many wrong entries are left, where it stands.

    Read-only on purpose. What is stored is a hash, so nothing here can hand out a working code;
    with the email mode on Console the digits show up in the application log instead.
    """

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
