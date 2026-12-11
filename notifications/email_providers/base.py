"""Common provider interface, transport and error classification.

Providers are deliberately transport-thin: each builds one provider-shaped
payload from a ``NormalizedMessage``, calls ``_transport`` once (stdlib
urllib over HTTPS — no extra dependency, port 443 is never blocked the way
Render Free blocks SMTP ports) and normalizes the answer into a
``ProviderResult``. The dispatcher never sees provider HTTP details.

Error categories drive dispatcher behaviour:

* ``accepted``                -> delivery accepted by provider (quota consumed)
* ``temporary``               -> 5xx / connect error before acceptance: quota
                                 released, fallback to the next provider allowed
* ``rate_limited``            -> HTTP 429: quota released, fallback allowed,
                                 provider parked until ``rate_limited_until``
* ``permanent_recipient``     -> bad address etc.: quota released, NO fallback,
                                 delivery rejected (retrying cannot help)
* ``permanent_message``       -> sender/content rejected by this provider:
                                 quota released, NO fallback for content errors,
                                 fallback allowed only for provider-side sender/
                                 auth problems (``permanent_provider``)
* ``permanent_provider``      -> invalid credentials / unverified sender on
                                 *this* provider: quota released, fallback
                                 allowed, provider marked down
* ``uncertain``               -> timeout after the request was sent: the
                                 provider may have accepted it, so quota stays
                                 consumed, NO blind fallback, delivery parked
                                 as ``unknown`` for inspection/reconciliation
"""

import json
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from email.utils import parseaddr

ACCEPTED = "accepted"
TEMPORARY = "temporary"
RATE_LIMITED = "rate_limited"
PERMANENT_RECIPIENT = "permanent_recipient"
PERMANENT_MESSAGE = "permanent_message"
PERMANENT_PROVIDER = "permanent_provider"
UNCERTAIN = "uncertain"
CONFIGURATION = "configuration"

# Categories after which sending the same payload via another provider is safe.
FALLBACK_SAFE = {TEMPORARY, RATE_LIMITED, PERMANENT_PROVIDER}
# Categories that are permanent for this delivery (never retried as-is).
PERMANENT = {PERMANENT_RECIPIENT, PERMANENT_MESSAGE}
# Categories that are permanent for this provider but not for the message.
PROVIDER_PERMANENT = {PERMANENT_PROVIDER, CONFIGURATION}


class ProviderTransportError(Exception):
    """A request that never produced an HTTP response."""

    def __init__(self, message, kind):
        super().__init__(message)
        self.kind = kind  # "timeout" | "connect"


@dataclass
class NormalizedMessage:
    delivery_uuid: str = ""
    category: str = ""
    from_email: str = ""
    from_name: str = ""
    to: list = field(default_factory=list)
    cc: list = field(default_factory=list)
    bcc: list = field(default_factory=list)
    reply_to: list = field(default_factory=list)
    subject: str = ""
    text: str = ""
    html: str = ""
    attachments: list = field(default_factory=list)  # {name, mimetype, content(bytes)}
    headers: dict = field(default_factory=dict)


@dataclass
class ProviderResult:
    accepted: bool = False
    category: str = TEMPORARY
    provider_message_id: str = ""
    http_status: int = None
    error_message: str = ""
    retry_after_seconds: int = None

    @property
    def fallback_safe(self):
        return self.category in FALLBACK_SAFE

    @property
    def is_permanent(self):
        return self.category in PERMANENT

    @property
    def is_uncertain(self):
        return self.category == UNCERTAIN


def parse_address(value):
    """``"Name <a@b>"`` / ``"a@b"`` -> (name, email)."""
    if isinstance(value, dict):
        return (value.get("name") or value.get("Name") or ""), (value.get("email") or value.get("Email") or "")
    name, email = parseaddr(str(value or ""))
    return name.strip(), email.strip()


def address_objects(values):
    out = []
    for value in values or []:
        name, email = parse_address(value)
        if email:
            obj = {"email": email}
            if name:
                obj["name"] = name
            out.append(obj)
        elif isinstance(value, dict) and value.get("email"):
            out.append({"email": value["email"]})
    return out


_SECRET_RE = re.compile(r"(?i)(api[-_ ]?key|api[-_ ]?secret|token|password|authorization|bearer)\s*[:=]?\s*[^\s,;\"']+")


def sanitize_error(text, secrets=()):
    """Strip credentials and truncate provider error text before storage/logging."""
    cleaned = str(text or "")
    for secret in secrets or ():
        if secret:
            cleaned = cleaned.replace(secret, "***")
    cleaned = _SECRET_RE.sub(r"\1=***", cleaned)
    # Password-reset URLs carry single-use tokens; never persist them via logs.
    cleaned = re.sub(r"(https?://\S*?/password-reset/\S+)", r"\1", cleaned)
    cleaned = re.sub(r"(/password-reset/)[A-Za-z0-9_\-]{8,}/", r"\1***/", cleaned)
    return " ".join(cleaned.split())[:500]


def classify_http_status(status, body_text=""):
    """Map an HTTP status (+ body hints) to an error category."""
    text = (body_text or "").lower()
    if status == 429:
        return RATE_LIMITED
    if status in (408,):
        return UNCERTAIN
    if status in (401, 403):
        return PERMANENT_PROVIDER
    if status >= 500:
        return TEMPORARY
    if status >= 400:
        if any(word in text for word in (
            "invalid email", "invalid recipient", "user unknown", "no such user",
            "recipient", "does not exist", "mailbox not found", "address rejected",
        )) and "sender" not in text:
            return PERMANENT_RECIPIENT
        if any(word in text for word in (
            "sender", "from address", "not a valid sender", "domain not verified",
            "unverified", "api key", "apikey", "secret key", "token", "authentication",
            "unauthorized", "permission",
        )):
            return PERMANENT_PROVIDER
        if any(word in text for word in (
            "invalid address", "invalid email address", "bad address",
        )):
            return PERMANENT_RECIPIENT
        return PERMANENT_MESSAGE
    return TEMPORARY


def retry_after_seconds(headers):
    if not headers:
        return None
    try:
        value = headers.get("Retry-After") or headers.get("retry-after")
        return int(value) if value else None
    except (TypeError, ValueError):
        return None


class BaseEmailProvider:
    """One provider. ``config`` is a ProviderConfig (attribute access only)."""

    kind = ""

    def __init__(self, config, timeout=15):
        self.config = config
        self.timeout = timeout

    # -- interface ---------------------------------------------------------
    def send(self, message):
        raise NotImplementedError

    def validate_configuration(self):
        return self.config.validate_configuration()

    def test_connection(self):
        """Returns (ok, message). Default: pure configuration validation."""
        valid, message = self.validate_configuration()
        return valid, message or "Configuration looks complete."

    def normalize_response(self, status, body):
        result = ProviderResult(http_status=status)
        if 200 <= status < 300:
            result.accepted = True
            result.category = ACCEPTED
            return result
        text = body if isinstance(body, str) else ""
        result.category = classify_http_status(status, text)
        result.error_message = text[:500]
        return result

    def classify_error(self, error):
        if isinstance(error, ProviderTransportError):
            return UNCERTAIN if error.kind == "timeout" else TEMPORARY
        return TEMPORARY

    # -- helpers -----------------------------------------------------------
    def sender_for(self, message):
        """Provider-configured sender wins; otherwise the message's sender."""
        email = (getattr(self.config, "sender_email", "") or "").strip()
        name = (getattr(self.config, "sender_name", "") or "").strip()
        if email:
            return name, email
        parsed_name, parsed_email = parse_address(message.from_email or "")
        return (name or parsed_name or message.from_name or ""), (parsed_email or message.from_email or "")

    def _transport(self, method, url, headers, body_bytes, timeout=None):
        """One HTTPS request via stdlib. Returns (status, body_text, headers).

        HTTP error statuses are returned, not raised; network failures raise
        ``ProviderTransportError`` distinguishing timeout (uncertain) from
        connect failures (safe to fall back).
        """
        request = urllib.request.Request(url, data=body_bytes, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                return response.status, response.read().decode("utf-8", "replace"), response.headers
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace"), exc.headers
        except (socket.timeout, TimeoutError) as exc:
            raise ProviderTransportError(str(exc) or "request timed out", "timeout") from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            kind = "timeout" if isinstance(reason, (socket.timeout, TimeoutError)) else "connect"
            raise ProviderTransportError(str(reason), kind) from exc
        except OSError as exc:
            raise ProviderTransportError(str(exc), "connect") from exc

    def _request_json(self, method, url, payload=None, headers=None, auth=None):
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        merged = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "FlameGrill-Email/1.0"}
        merged.update(headers or {})
        if auth:
            merged.update(auth)
        status, text, response_headers = self._transport(method, url, merged, body)
        try:
            parsed = json.loads(text) if text else {}
        except (ValueError, TypeError):
            parsed = {}
        return status, parsed, text, response_headers

    def _result_from_transport_error(self, exc):
        category = self.classify_error(exc)
        return ProviderResult(
            accepted=False,
            category=category,
            error_message=sanitize_error(str(exc), getattr(self.config, "secret_values", ())),
        )
