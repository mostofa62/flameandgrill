"""Provider delivery-event webhooks.

Authenticity per provider documentation:

* Mailtrap signs every request with HMAC-SHA256 (``Mailtrap-Signature``
  header, hex) keyed by the webhook signing secret — verified here against
  the raw body when ``ProviderConfig.webhook_secret`` is set.
* Mailjet callbacks support HTTP Basic auth embedded in the callback URL —
  the password half is compared (constant-time) to ``webhook_secret``.
* Brevo does not sign payloads; webhooks are secured with bearer/basic auth
  or custom headers set at creation time — ``webhook_secret`` is checked as
  a bearer token, a basic-auth password, or an ``X-Webhook-Secret`` header.

When no secret is configured the event is accepted and logged with a
warning (pointing a provider at an unsecured URL before setting the secret
would silently drop real events; setting the secret is covered in
EMAIL_SYSTEM.md). Events are idempotent by fingerprint, matched to a
delivery by provider message id or by the delivery UUID embedded at send
time, and never mark a delivery ``delivered`` without an authoritative
provider event. Opens/clicks are recorded, not treated as delivery proof.
"""

import base64
import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime, timezone as dt_timezone

from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import EmailDelivery, ProviderConfig, ProviderWebhookEvent

logger = logging.getLogger(__name__)


def _provider_for_kind(kind):
    return (
        ProviderConfig.objects.filter(kind=kind, enabled=True).order_by("priority").first()
        or ProviderConfig.objects.filter(kind=kind).order_by("priority").first()
    )


def _basic_password(request):
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("basic "):
        return ""
    try:
        decoded = base64.b64decode(header.split(" ", 1)[1]).decode("utf-8")
    except Exception:
        return ""
    return decoded.split(":", 1)[1] if ":" in decoded else ""


def _secret_ok(request, kind, config, raw_body):
    secret = (getattr(config, "webhook_secret", "") or "").strip() if config else ""
    if not secret:
        logger.warning("Webhook for %s accepted without a configured webhook_secret.", kind)
        return True
    if kind == ProviderConfig.MAILTRAP:
        signature = request.headers.get("Mailtrap-Signature", "")
        expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        return bool(signature) and hmac.compare_digest(expected, signature.lower())
    if kind == ProviderConfig.MAILJET:
        candidates = [
            _basic_password(request),
            request.headers.get("X-Webhook-Secret", ""),
            request.GET.get("token", ""),
        ]
        return any(candidate and hmac.compare_digest(candidate, secret) for candidate in candidates)
    # Brevo: bearer token, basic-auth password, or custom header.
    auth = request.headers.get("Authorization", "")
    candidates = [
        auth[7:].strip() if auth.lower().startswith("bearer ") else "",
        _basic_password(request),
        request.headers.get("X-Webhook-Secret", ""),
        request.GET.get("token", ""),
    ]
    return any(candidate and hmac.compare_digest(candidate, secret) for candidate in candidates)


def _epoch_to_dt(value):
    try:
        return datetime.fromtimestamp(int(value), tz=dt_timezone.utc)
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _sanitize_payload(payload):
    if isinstance(payload, dict):
        return {
            key: _sanitize_payload(value)
            for key, value in payload.items()
            if not any(word in str(key).lower() for word in ("secret", "token", "password"))
        }
    if isinstance(payload, list):
        return [_sanitize_payload(item) for item in payload]
    return payload


def _delivery_uuid_from(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _find_delivery(kind, message_ids, delivery_uuid):
    if delivery_uuid is not None:
        found = EmailDelivery.objects.filter(delivery_uuid=delivery_uuid).first()
        if found:
            return found
    ids = [str(m).strip("<>") for m in message_ids if m]
    if not ids:
        return None
    deliveries = EmailDelivery.objects.filter(provider_message_id__in=ids).order_by("-created_at")
    # Prefer a delivery whose provider kind matches this webhook.
    for delivery in deliveries:
        provider_kind = delivery.provider.kind if delivery.provider_id else ""
        if not provider_kind or provider_kind == kind:
            return delivery
    return deliveries.first()


def _target_status(kind, raw_event, payload):
    event = str(raw_event or "").lower().strip()
    if kind == ProviderConfig.MAILJET:
        if event == "sent":
            return EmailDelivery.DELIVERED  # destination server accepted it
        if event == "bounce":
            return EmailDelivery.DEFERRED if payload.get("hard_bounce") is False else EmailDelivery.BOUNCED
        if event == "blocked":
            return EmailDelivery.REJECTED
        return ""
    if kind == ProviderConfig.MAILTRAP:
        return {
            "delivery": EmailDelivery.DELIVERED,
            "bounce": EmailDelivery.BOUNCED,
            "soft bounce": EmailDelivery.DEFERRED,
            "reject": EmailDelivery.REJECTED,
            "suspension": EmailDelivery.REJECTED,
        }.get(event, "")
    # Brevo payload events are snake_case.
    return {
        "delivered": EmailDelivery.DELIVERED,
        "request": EmailDelivery.ACCEPTED,
        "hard_bounce": EmailDelivery.BOUNCED,
        "soft_bounce": EmailDelivery.DEFERRED,
        "blocked": EmailDelivery.REJECTED,
        "invalid_email": EmailDelivery.REJECTED,
        "error": EmailDelivery.FAILED,
        "deferred": EmailDelivery.DEFERRED,
    }.get(event, "")


def _apply_status(delivery, target, event_at):
    if not target or delivery is None:
        return
    with transaction.atomic():
        row = EmailDelivery.objects.select_for_update().get(pk=delivery.pk)
        current = row.status
        when = event_at or timezone.now()
        updates = {}
        if target == EmailDelivery.DELIVERED:
            if current not in (EmailDelivery.BOUNCED, EmailDelivery.REJECTED, EmailDelivery.FAILED):
                updates = {"status": target, "delivered_at": when}
                if not row.accepted_at:
                    updates["accepted_at"] = when
        elif target == EmailDelivery.BOUNCED:
            if current != EmailDelivery.DELIVERED:
                updates = {"status": target, "failed_at": when}
        elif target in (EmailDelivery.REJECTED, EmailDelivery.FAILED):
            if current != EmailDelivery.DELIVERED:
                updates = {"status": target, "failed_at": when}
        elif target == EmailDelivery.DEFERRED:
            if current in (EmailDelivery.ACCEPTED, EmailDelivery.UNKNOWN, EmailDelivery.PENDING, EmailDelivery.PROCESSING):
                updates = {"status": target}
        elif target == EmailDelivery.ACCEPTED:
            if current in (EmailDelivery.UNKNOWN, EmailDelivery.PENDING, EmailDelivery.PROCESSING):
                updates = {"status": target, "accepted_at": when}
        if updates:
            for field, value in updates.items():
                setattr(row, field, value)
            row.save(update_fields=[*updates.keys(), "updated_at"])


def _process_events(kind, events):
    config = _provider_for_kind(kind)
    processed = 0
    duplicates = 0
    for event in events:
        if not isinstance(event, dict):
            continue
        raw_event = event.get("event") or ""
        message_ids = []
        delivery_uuid = None
        event_at = None
        email = event.get("email") or ""
        if kind == ProviderConfig.MAILJET:
            message_ids = [event.get("Message_GUID"), event.get("MessageID"), event.get("mj_message_id")]
            delivery_uuid = _delivery_uuid_from(event.get("CustomID") or event.get("CustomId"))
            event_at = _epoch_to_dt(event.get("time"))
        elif kind == ProviderConfig.MAILTRAP:
            message_ids = [event.get("message_id")]
            variables = event.get("custom_variables") or {}
            delivery_uuid = _delivery_uuid_from(variables.get("delivery_uuid"))
            event_at = _epoch_to_dt(event.get("timestamp"))
        else:  # Brevo
            message_ids = [event.get("message-id") or event.get("messageId")]
            for tag in event.get("tags") or []:
                delivery_uuid = _delivery_uuid_from(tag) or delivery_uuid
            custom = event.get("X-Mailin-custom") or event.get("X-FG-Delivery-Id") or ""
            delivery_uuid = _delivery_uuid_from(custom) or delivery_uuid
            event_at = _epoch_to_dt(event.get("ts_event") or event.get("ts"))

        event_id = event.get("event_id") or ""
        fingerprint_source = "|".join(
            str(part or "") for part in (kind, raw_event, email, event_id, event_at.isoformat() if event_at else "", message_ids[0] if message_ids else "")
        )
        fingerprint = hashlib.sha256(fingerprint_source.encode("utf-8")).hexdigest()
        delivery = _find_delivery(kind, message_ids, delivery_uuid)
        _record, created = ProviderWebhookEvent.objects.get_or_create(
            fingerprint=fingerprint,
            defaults={
                "provider": config,
                "provider_kind": kind,
                "delivery": delivery,
                "provider_message_id": str(message_ids[0]).strip("<>") if message_ids and message_ids[0] else "",
                "event_type": str(raw_event)[:40],
                "event_at": event_at,
                "payload": _sanitize_payload(event),
                "processed": True,
            },
        )
        if not created:
            duplicates += 1
            continue
        processed += 1
        _apply_status(delivery, _target_status(kind, raw_event, event), event_at)
    return processed, duplicates


def _handle(request, kind):
    raw_body = request.body or b""
    config = _provider_for_kind(kind)
    if not _secret_ok(request, kind, config, raw_body):
        return JsonResponse({"ok": False, "error": "invalid webhook authentication"}, status=401)
    content_type = request.headers.get("Content-Type", "")
    try:
        text = raw_body.decode("utf-8")
        if kind == ProviderConfig.MAILTRAP and "jsonl" in content_type:
            events = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            parsed = json.loads(text) if text.strip() else {}
            if isinstance(parsed, list):
                events = parsed
            elif isinstance(parsed, dict) and isinstance(parsed.get("events"), list):
                events = parsed["events"]
            elif isinstance(parsed, dict):
                events = [parsed]
            else:
                events = []
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "invalid JSON payload"}, status=400)
    processed, duplicates = _process_events(kind, events)
    return JsonResponse({"ok": True, "processed": processed, "duplicates": duplicates})


@csrf_exempt
@require_http_methods(["POST"])
def mailjet_webhook(request):
    return _handle(request, ProviderConfig.MAILJET)


@csrf_exempt
@require_http_methods(["POST"])
def mailtrap_webhook(request):
    return _handle(request, ProviderConfig.MAILTRAP)


@csrf_exempt
@require_http_methods(["POST"])
def brevo_webhook(request):
    return _handle(request, ProviderConfig.BREVO)
