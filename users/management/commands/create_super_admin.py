import sys
from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create (or promote) a superuser identified by email for the admin panel."

    def add_arguments(self, parser):
        parser.add_argument("--email")
        parser.add_argument("--full-name")
        parser.add_argument("--phone")
        parser.add_argument("--password")
        parser.add_argument(
            "--update",
            action="store_true",
            help="Promote an existing account to superuser instead of stopping.",
        )

    def handle(self, *args, **options):
        user_model = get_user_model()
        email = self._value(options, "email", "Email address").lower()
        full_name = self._value(options, "full_name", "Full name")
        phone = self._value(options, "phone", "Phone number")
        password = self._password(options)

        user = user_model.objects.filter(email__iexact=email).first()
        if user is not None and not options["update"]:
            raise CommandError(
                f"{user.email} already exists. Re-run with --update to make it a superuser."
            )
        created = user is None
        if created:
            user = user_model()

        user.email = email
        user.full_name = full_name
        user.phone = phone
        user.is_staff = True
        user.is_superuser = True
        user.is_active = True
        user.set_password(password)

        try:
            validate_password(password, user)
            user.full_clean(exclude=["last_login", "date_joined"])
        except ValidationError as errors:
            raise CommandError(f"Could not save the user: {self._describe(errors)}")

        user.save()

        label = "Superuser created" if created else "Existing user promoted"
        self.stdout.write(self.style.SUCCESS(f"{label}: {user.email} {phone}"))

    def _password(self, options):
        password = options["password"]
        if password:
            return password
        if not sys.stdin.isatty():
            raise CommandError("--password is required when running non-interactively.")
        try:
            password = getpass("Password: ")
            if password != getpass("Password again: "):
                raise CommandError("Passwords do not match.")
        except (EOFError, KeyboardInterrupt):
            raise CommandError("--password is required when running non-interactively.")
        return password

    def _value(self, options, key, label):
        value = (options.get(key) or "").strip()
        if value:
            return value
        if not sys.stdin.isatty():
            raise CommandError(f"--{key.replace('_', '-')} is required when running non-interactively.")
        try:
            value = input(f"{label}: ").strip()
        except (EOFError, KeyboardInterrupt):
            raise CommandError(f"--{key.replace('_', '-')} is required when running non-interactively.")
        if not value:
            raise CommandError(f"{label} cannot be empty.")
        return value

    @staticmethod
    def _describe(errors):
        if hasattr(errors, "message_dict"):
            return " | ".join(
                f"{field}: {' '.join(messages)}" for field, messages in errors.message_dict.items()
            )
        return " ".join(str(message) for message in errors.messages)
