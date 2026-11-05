"""Auth groups that decide what each account may do in the admin portal."""

from django.contrib.auth.models import Group, Permission
from django.db.models import Q

CUSTOMER = "customer"
CUSTOMER_MANAGER = "customer manager"

# What a customer manager may reach: the whole menu, plus a read-only look at the
# customers who signed up. Nothing else — orders, accounts and site settings stay closed.
MANAGER_PERMISSIONS = (
    ("foods", "category", ("add", "change", "delete", "view")),
    ("foods", "food", ("add", "change", "delete", "view")),
    ("users", "customer", ("view",)),
)


def customer_group():
    group, _ = Group.objects.get_or_create(name=CUSTOMER)
    return group


def make_customer(user):
    user.groups.add(customer_group())


def seed_customer_manager():
    group, _ = Group.objects.get_or_create(name=CUSTOMER_MANAGER)
    wanted = Q()
    for app_label, model, actions in MANAGER_PERMISSIONS:
        wanted |= Q(
            content_type__app_label=app_label,
            content_type__model=model,
            codename__in=[f"{action}_{model}" for action in actions],
        )
    group.permissions.set(Permission.objects.filter(wanted))
    return group
