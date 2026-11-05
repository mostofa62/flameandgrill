from django.contrib.auth.tokens import default_token_generator
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode


def claim_url(user, request=None):
    """The set-your-password link for an account that is still waiting to be claimed.

    Django's own reset machinery does the validating, so the link is good for the same three
    days as a password reset and stops working the moment a password is set.
    """
    path = reverse(
        "accounts:password_reset_confirm",
        kwargs={
            "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": default_token_generator.make_token(user),
        },
    )
    return request.build_absolute_uri(path) if request is not None else path
