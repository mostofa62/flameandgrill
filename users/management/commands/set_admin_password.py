"""Rotate the password on a superuser account, found by its email or its mobile number.

The admin panel signs people in through ``EmailOrPhoneBackend``, so this accepts the same two
things a person would type into that box and looks the account up the same way.
"""

import sys
from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from users.phones import comparable_digits


class Command(BaseCommand):
    help = "Set a new password on a superuser account, given its email address or mobile number."

    def add_arguments(self, parser):
        parser.add_argument("identifier", help="The account's email address or mobile number.")
        parser.add_argument(
            "--password",
            help="New password. Leaving it out prompts for it twice, which keeps it out of the "
            "shell history and the process list.",
        )

    def handle(self, *args, **options):
        identifier = (options["identifier"] or "").strip()
        if not identifier:
            raise CommandError("Give the account's email address or mobile number.")
        user = self._find(identifier)
        password = options["password"] or self._prompt()

        try:
            validate_password(password, user)
        except ValidationError as errors:
            raise CommandError("That password will not do: " + " ".join(errors.messages))

        user.set_password(password)
        user.save(update_fields=["password"])
        self.stdout.write(self.style.SUCCESS(f"Password updated for {user.email}."))
        for note in self._notes(user):
            self.stderr.write(self.style.WARNING(note))

    def _find(self, identifier):
        user_model = get_user_model()
        if "@" in identifier:
            matches = list(user_model.objects.filter(email__iexact=identifier))
        else:
            target = comparable_digits(identifier)
            if not target:
                raise CommandError(f"{identifier} is neither an email address nor a phone number.")
            # Mirrors sign-in: the number does not have to be typed the way it was saved.
            matches = [
                user
                for user in user_model.objects.exclude(phone="").order_by("pk")
                if comparable_digits(user.phone) == target
            ]

        if not matches:
            raise CommandError(f"No account on file for {identifier}.")

        superusers = [user for user in matches if user.is_superuser]
        if not superusers:
            raise CommandError(
                f"{identifier} belongs to "
                f"{', '.join(user.email for user in matches)}, which is not a superuser. "
                "Use create_super_admin --update to promote it first."
            )
        if len(superusers) > 1:
            self.stderr.write(
                self.style.WARNING(
                    "Several superusers match, so the first by id is the one changed: "
                    + ", ".join(user.email for user in superusers)
                )
            )
        return superusers[0]

    def _prompt(self):
        if not sys.stdin.isatty():
            raise CommandError("--password is required when running non-interactively.")
        try:
            password = getpass("New password: ")
            if password != getpass("New password again: "):
                raise CommandError("Passwords do not match.")
        except (EOFError, KeyboardInterrupt):
            raise CommandError("--password is required when running non-interactively.")
        return password

    @staticmethod
    def _notes(user):
        # The password is saved either way; these are the other two boxes that keep a superuser
        # out of the panel, and they are easy to blame on the new password.
        notes = []
        if not user.is_staff:
            notes.append(f"{user.email} is a superuser but is_staff is off, so the panel will still refuse them.")
        if not user.is_active:
            notes.append(f"{user.email} is inactive, so signing in will fail until that is turned back on.")
        return notes
