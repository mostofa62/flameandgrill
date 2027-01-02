from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group
from django.db.models import Count
from django.urls import path, reverse
from django.utils.html import format_html

from .admin_actions import delete_user, toggle_user_active
from .forms import UserChangeForm, UserCreateForm
from .models import Customer, CustomerManager, User


@admin.register(User)
class CustomUserAdmin(BaseUserAdmin):
    form = UserChangeForm
    add_form = UserCreateForm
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
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("full_name", "email", "phone", "password1", "password2", "account_role", "is_staff", "is_active"),
            },
        ),
    )
    list_display = ("email", "full_name", "phone", "is_staff", "is_superuser", "is_active")
    list_filter = ("is_staff", "is_superuser", "is_active", "groups")
    search_fields = ("email", "full_name", "phone")
    ordering = ("email",)
    filter_horizontal = ("groups", "user_permissions")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        role = form.cleaned_data.get("account_role")
        if role:
            group_name = "customer manager" if role == "manager" else "customer"
            group, _ = Group.objects.get_or_create(name=group_name)
            obj.groups.add(group)
            if role == "manager":
                obj.is_staff = True
                obj.save(update_fields=["is_staff"])


class GroupListAdmin(admin.ModelAdmin):
    """List users in a role with row actions (no password/hash shown)."""

    role = ""
    fields = ("email", "full_name", "phone", "is_staff", "is_active", "date_joined", "last_login")
    readonly_fields = ("date_joined", "last_login")
    list_display = ("email", "full_name", "phone", "order_count", "is_active", "row_actions", "date_joined")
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

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                "<int:pk>/toggle-active/",
                self.admin_site.admin_view(self.toggle_active_view),
                name=f"users_{self.role}_toggle_active",
            ),
            path(
                "<int:pk>/delete-user/",
                self.admin_site.admin_view(self.delete_user_view),
                name=f"users_{self.role}_delete_user",
            ),
        ]
        return custom + urls

    def toggle_active_view(self, request, pk):
        return toggle_user_active(request, pk, self.role)

    def delete_user_view(self, request, pk):
        return delete_user(request, pk, self.role)

    @admin.display(description="Orders", ordering="order_count")
    def order_count(self, obj):
        return obj.order_count

    @admin.display(description="Actions")
    def row_actions(self, obj):
        toggle_url = reverse(f"admin:users_{self.role}_toggle_active", args=[obj.pk])
        delete_url = reverse(f"admin:users_{self.role}_delete_user", args=[obj.pk])
        toggle_label = "Suspend" if obj.is_active else "Activate"
        return format_html(
            '<form method="post" action="{}" style="display:inline;margin-right:6px;">'
            '<input type="hidden" name="csrfmiddlewaretoken" value="{}">'
            '<button type="submit" class="button">{}</button></form>'
            '<form method="post" action="{}" style="display:inline;" onsubmit="return confirm(\'Delete this user? This cannot be undone.\');">'
            '<input type="hidden" name="csrfmiddlewaretoken" value="{}">'
            '<button type="submit" class="button">Delete</button></form>',
            toggle_url,
            self._csrf_token(),
            toggle_label,
            delete_url,
            self._csrf_token(),
        )

    def _csrf_token(self):
        # csrf token injected in changelist via template tag is not available here; use cookie-less
        # forms with session csrf by rendering token from request in list display via get_list_display?
        # Simpler: output buttons that post to endpoints where CsrfViewMiddleware validates cookie+header not needed for standard form.
        # We'll include token via request stored on admin instance.
        return getattr(self, "_request_csrf", "")

    def changelist_view(self, request, extra_context=None):
        from django.middleware.csrf import get_token

        self._request_csrf = get_token(request)
        return super().changelist_view(request, extra_context=extra_context)

    def has_add_permission(self, request):
        # Create users from the main Users add form so role/group can be chosen there.
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Customer)
class CustomerAdmin(GroupListAdmin):
    role = "customer"


@admin.register(CustomerManager)
class CustomerManagerAdmin(GroupListAdmin):
    role = "manager"
