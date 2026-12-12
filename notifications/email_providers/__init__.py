"""Provider adapters behind one interface. Add a provider by writing one
adapter here and registering its kind in ``get_provider`` — the dispatcher
and models do not change."""

from .base import (
    ACCEPTED,
    PERMANENT,
    PERMANENT_MESSAGE,
    PERMANENT_PROVIDER,
    PERMANENT_RECIPIENT,
    RATE_LIMITED,
    TEMPORARY,
    UNCERTAIN,
    BaseEmailProvider,
    NormalizedMessage,
    ProviderResult,
    ProviderTransportError,
    sanitize_error,
)
from .brevo import BrevoProvider
from .gmail import GmailProvider
from .mailjet import MailjetProvider
from .mailtrap import MailtrapProvider
from .smtp_provider import ConsoleProvider, SmtpProvider

PROVIDER_CLASSES = {
    "mailjet": MailjetProvider,
    "mailtrap": MailtrapProvider,
    "brevo": BrevoProvider,
    "gmail": GmailProvider,
    "smtp": SmtpProvider,
    "console": ConsoleProvider,
}


def get_provider(config, timeout=15):
    cls = PROVIDER_CLASSES.get(getattr(config, "kind", ""))
    if cls is None:
        raise ValueError(f"No email provider adapter for kind {getattr(config, 'kind', '')!r}.")
    return cls(config, timeout=timeout)


__all__ = [
    "ACCEPTED",
    "PERMANENT",
    "PERMANENT_MESSAGE",
    "PERMANENT_PROVIDER",
    "PERMANENT_RECIPIENT",
    "RATE_LIMITED",
    "TEMPORARY",
    "UNCERTAIN",
    "BaseEmailProvider",
    "NormalizedMessage",
    "ProviderResult",
    "ProviderTransportError",
    "sanitize_error",
    "BrevoProvider",
    "GmailProvider",
    "MailjetProvider",
    "MailtrapProvider",
    "SmtpProvider",
    "ConsoleProvider",
    "PROVIDER_CLASSES",
    "get_provider",
]
