from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

from .phones import comparable_digits


class EmailOrPhoneBackend(ModelBackend):
    """Sign in with the account's email or its phone number."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        user_model = get_user_model()
        identifier = (username or kwargs.get("email") or "").strip()
        resolved = None

        if identifier:
            if "@" not in identifier:
                resolved = self._by_phone(user_model, identifier)

        if resolved is not None:
            username = resolved.get_username()

        return super().authenticate(request, username=username, password=password, **kwargs)

    @staticmethod
    def _by_phone(user_model, identifier):
        exact = user_model.objects.filter(phone=identifier).order_by("pk").first()
        if exact:
            return exact
        target = comparable_digits(identifier)
        for user in user_model.objects.exclude(phone=""):
            if comparable_digits(user.phone) == target:
                return user
        return None
