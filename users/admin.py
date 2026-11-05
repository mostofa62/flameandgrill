from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.db.models import Count

from .forms import RegisterForm, UserChangeForm
from .models import Customer, CustomerManager, User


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
