from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from users.groups import CUSTOMER, CUSTOMER_MANAGER, customer_group, seed_customer_manager

# Throwaway logins so the Customers and Customer managers lists have rows to look at.
DEFAULT_DEMO_PASSWORD = "Demo#Grill77"

DEMO_MANAGER = {
    "email": "manager@flamegrill.test",
    "full_name": "Menu Manager",
    "phone": "01711000111",
}

DEMO_CUSTOMERS = (
    {"email": "rahim@example.com", "full_name": "Rahim Uddin", "phone": "01712345678"},
    {"email": "nabila@example.com", "full_name": "Nabila Karim", "phone": "01823456789"},
    {"email": "sabbir@example.com", "full_name": "Sabbir Ahmed", "phone": "01934567890"},
    {"email": "chloe@example.com", "full_name": "Chloe Martin", "phone": "0412345678"},
)


class Command(BaseCommand):
    help = "Create the customer and customer manager groups (menu-only admin access)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--make-manager",
            action="append",
            default=[],
            metavar="EMAIL",
            help="Give this existing account staff login plus menu-only access. Repeatable.",
        )
        parser.add_argument(
            "--demo",
            action="store_true",
            help="Also create one staff manager and a few customer accounts to look at.",
        )
        parser.add_argument(
            "--demo-password",
            default=DEFAULT_DEMO_PASSWORD,
            help=f"Password for the --demo accounts (default: {DEFAULT_DEMO_PASSWORD}).",
        )

    def handle(self, *args, **options):
        user_model = get_user_model()
        manager_group = seed_customer_manager()
        self.stdout.write(
            f"Groups ready: {CUSTOMER} and {CUSTOMER_MANAGER} "
            f"({manager_group.permissions.count()} permissions)."
        )

        for email in options["make_manager"]:
            try:
                user = user_model.objects.get(email__iexact=email)
            except user_model.DoesNotExist as exc:
                raise CommandError(f"No account with email {email!r}. Create it first.") from exc
            user.groups.add(manager_group)
            user.is_staff = True
            user.save(update_fields=["is_staff"])
            self.stdout.write(self.style.SUCCESS(f"{user.email} can now manage the menu only."))

        if options["demo"]:
            self._seed_demo(user_model, manager_group, options["demo_password"])

    def _seed_demo(self, user_model, manager_group, password):
        manager, created = self._account(
            user_model, DEMO_MANAGER, password, staff=True, groups=(manager_group,)
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"{'Demo manager created' if created else 'Demo manager updated'}: "
                f"{manager.email} (staff, menu only)"
            )
        )
        for spec in DEMO_CUSTOMERS:
            customer, created = self._account(user_model, spec, password, groups=(customer_group(),))
            if created:
                self.stdout.write(f"Demo customer: {customer.email}")

        self.stdout.write(
            self.style.WARNING(
                f"All demo accounts sign in with {password!r}. Delete them before the site "
                "is public."
            )
        )

    @staticmethod
    def _account(user_model, spec, password, *, staff=False, groups=()):
        user = user_model.objects.filter(email__iexact=spec["email"]).first()
        if user is None:
            user = user_model.objects.create_user(
                email=spec["email"],
                password=password,
                full_name=spec["full_name"],
                phone=spec["phone"],
                is_staff=staff,
            )
            created = True
        else:
            # Re-running never resets a password that someone has already changed.
            user.full_name = spec["full_name"]
            user.phone = spec["phone"]
            if staff:
                user.is_staff = True
            user.save(update_fields=["full_name", "phone", "is_staff"])
            created = False
        for group in groups:
            user.groups.add(group)
        return user, created
