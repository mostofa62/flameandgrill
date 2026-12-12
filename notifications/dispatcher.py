"""Provider selection, quota-safe delivery and attempt recording.

One processing round (``deliver``) claims the delivery row, picks providers
according to the admin-configured strategy on ``EmailSetting``, reserves
quota under a row lock *before* each submission, and settles that
reservation by outcome:

* accepted            -> reservation becomes confirmed usage
* temporary / 429 /
  provider-permanent  -> reservation released; next provider may be tried
                         when fallback is enabled for the strategy
* permanent recipient
  / message           -> reservation released; NO fallback, delivery rejected
* uncertain (timeout) -> reservation stays consumed (the provider may have
                         accepted it), NO blind fallback, status ``unknown``

A delivery linked to a ``Notification`` keeps that row's status in step; the
Notification row remains the retry schedule for queued mail, while rows
created directly through Django's mail API are swept by
``tasks.dispatch_due_deliveries``.
"""

import base64
import logging
import random
from dataclasses import dataclass
from datetime import timedelta
from email.utils import parseaddr

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .email_providers import (
    PERMANENT,
    PERMANENT_PROVIDER,
    RATE_LIMITED,
    TEMPORARY,
    UNCERTAIN,
    get_provider,
    sanitize_error,
)
from .email_providers.base import CONFIGURATION
from .models import (
    EmailDelivery,
    EmailDeliveryAttempt,
    EmailSetting,
    Notification,
    ProviderConfig,
)

logger = logging.getLogger(__name__)


class EmailDeliveryError(Exception):
    """Raised by the sending layer when a delivery did not get accepted."""

    def __init__(self, message, category="", delivery_uuid=""):
        super().__init__(message)
        self.category = category
        self.delivery_uuid = delivery_uuid

    @property
    def permanent(self):
        return self.category in PERMANENT


@dataclass
class DeliveryOutcome:
    accepted: bool = False
    status: str = EmailDelivery.PENDING
    category: str = ""
    provider_kind: str = ""
    provider_message_id: str = ""
    delivery_uuid: str = ""
    error_message: str = ""

    @property
    def is_permanent(self):
        return self.category in PERMANENT

    @property
    def is_uncertain(self):
        return self.status == EmailDelivery.UNKNOWN


def backoff_for(attempts):
    base = getattr(settings, "NOTIFICATION_RETRY_BASE_SECONDS", 60)
    cap = getattr(settings, "NOTIFICATION_RETRY_MAX_SECONDS", 3600)
    seconds = min(base * 2 ** max(attempts - 1, 0), cap)
    jitter = random.uniform(0, max(1, seconds * 0.1))
    return timedelta(seconds=seconds + jitter)


def normalized_message(delivery):
    from .email_providers import NormalizedMessage

    attachments = []
    for att in delivery.attachments or []:
        if not isinstance(att, dict):
            continue
        content = att.get("content") or b""
        if att.get("content_b64") and not content:
            try:
                content = base64.b64decode(att["content_b64"])
            except Exception:
                content = b""
        attachments.append(
            {
                "name": att.get("name") or "attachment",
                "mimetype": att.get("mimetype") or att.get("content_type") or "application/octet-stream",
                "content": content if isinstance(content, bytes) else str(content).encode("utf-8"),
            }
        )
    parsed_name, parsed_email = parseaddr(delivery.from_email or "")
    return NormalizedMessage(
        delivery_uuid=str(delivery.delivery_uuid),
        category=delivery.category,
        from_email=parsed_email or delivery.from_email or "",
        from_name=parsed_name or "",
        to=list(delivery.recipients or ([delivery.recipient] if delivery.recipient else [])),
        cc=list(delivery.cc_recipients or []),
        bcc=list(delivery.bcc_recipients or []),
        reply_to=list(delivery.reply_to_recipients or []),
        subject=delivery.subject or "",
        text=delivery.text_body or "",
        html=delivery.html_body or "",
        attachments=attachments,
        headers=dict(delivery.headers or {}),
    )


def ensure_delivery_for_notification(notification):
    """Return the linked delivery, creating one for legacy Notification rows."""
    existing = EmailDelivery.objects.filter(notification=notification).first()
    if existing:
        return existing
    order = notification.order if notification.channel == Notification.EMAIL else None
    return EmailDelivery.objects.create(
        category=EmailDelivery.ORDER_CONFIRMATION if order else EmailDelivery.GENERAL,
        recipient=notification.recipient,
        recipients=[notification.recipient] if notification.recipient else [],
        from_email=settings.DEFAULT_FROM_EMAIL,
        subject=notification.subject,
        text_body=notification.body,
        notification=notification if notification.channel == Notification.EMAIL else None,
        order=order,
        max_attempts=notification.max_attempts,
        next_attempt_at=notification.next_attempt_at,
    )


def _separate_smtp_provider(setting):
    """The separate SMTP setting (Email Settings → SMTP server) as a provider.

    This is a first-class transport, not a fallback: when the separate
    setting is 'Actual' and complete it joins selection at priority 50 and
    takes precedence over the SMTP provider *row* (which remains available
    for quota/strategy-based SMTP when the separate setting is off). It has
    no internal quota counters — to quota-limit SMTP, use the row instead.
    """
    name, email = parseaddr(setting.from_address or "")
    return ProviderConfig(
        kind=ProviderConfig.SMTP,
        enabled=True,
        priority=50,
        sender_email=email or setting.from_address,
        sender_name=name,
        smtp_host=setting.host,
        smtp_port=setting.port or 587,
        smtp_username=setting.username,
        smtp_password=setting.password,
        smtp_use_tls=setting.use_tls,
        smtp_use_ssl=setting.use_ssl,
        smtp_timeout=getattr(settings, "EMAIL_TIMEOUT", 15),
    )


def _legacy_providers(setting):
    """Transient providers when no ProviderConfig rows exist at all."""
    name, email = parseaddr(setting.from_address or "")
    if setting.is_smtp_ready:
        return [_separate_smtp_provider(setting)]
    if setting.uses_smtp:
        logger.warning(
            "Email Settings are set to smtp but host, from address or password is missing; "
            "falling back to the console provider (visible in delivery attempts)."
        )
    return [
        ProviderConfig(
            kind=ProviderConfig.CONSOLE,
            enabled=True,
            priority=90,
            sender_email=email,
            sender_name=name,
        )
    ]


def _all_providers(setting):
    rows = list(ProviderConfig.objects.all())
    if setting.is_smtp_ready:
        # Separate SMTP setting is configured: it participates directly and
        # replaces the SMTP provider row (avoid sending via two SMTP configs
        # that could drift apart). Other provider rows are unaffected.
        return [p for p in rows if p.kind != ProviderConfig.SMTP] + [_separate_smtp_provider(setting)]
    if rows:
        return rows
    return _legacy_providers(setting)


def ordered_candidates(setting, tz_name=None):
    """Eligible providers in the order this strategy should try them."""
    tz_name = tz_name or setting.quota_timezone or "Asia/Dhaka"
    now = timezone.now()
    eligible = [p for p in _all_providers(setting) if p.is_eligible(tz_name, now)]
    if not eligible:
        return []
    by_priority = sorted(eligible, key=lambda p: (p.priority, p.kind))
    strategy = setting.strategy

    if strategy == EmailSetting.SINGLE:
        if setting.single_provider_id:
            chosen = [p for p in eligible if p.pk == setting.single_provider_id]
            if not chosen and setting.single_provider_id:
                # The separate SMTP setting replaces the SMTP row (pk=None);
                # match it by kind so "single: SMTP" still selects it.
                single_kind = getattr(setting.single_provider, "kind", "")
                chosen = [p for p in eligible if p.kind == single_kind][:1] if single_kind else []
            if chosen:
                rest = [p for p in by_priority if p not in chosen]
                return chosen + rest if setting.fallback_enabled else chosen
            return by_priority if setting.fallback_enabled else []
        return by_priority[:1] if not setting.fallback_enabled else by_priority

    if strategy == EmailSetting.PRIORITY:
        return by_priority

    if strategy == EmailSetting.QUOTA_AWARE:
        def remaining_key(p):
            remaining = p.remaining(tz_name, now)
            daily = remaining.get("daily")
            monthly = remaining.get("monthly")
            value = daily if daily is not None else monthly
            return (-(value if value is not None else float("inf")), p.priority, p.kind)

        return sorted(eligible, key=remaining_key)

    if strategy == EmailSetting.ROUND_ROBIN:
        with transaction.atomic():
            row = EmailSetting.objects.select_for_update().get(pk=setting.pk)
            counter = row.round_robin_counter
            row.round_robin_counter = counter + 1
            row.save(update_fields=["round_robin_counter"])
        start = counter % len(by_priority)
        return by_priority[start:] + by_priority[:start]

    if strategy == EmailSetting.LEAST_USED:
        return sorted(eligible, key=lambda p: (p.usage_ratio(tz_name, now), p.priority, p.kind))

    # Combined: least-used first, then most remaining quota, then priority.
    def combined_key(p):
        remaining = p.remaining(tz_name, now)
        daily = remaining.get("daily")
        return (p.usage_ratio(tz_name, now), -(daily if daily is not None else float("inf")), p.priority, p.kind)

    return sorted(eligible, key=combined_key)


def _touch_provider(config, tz_name, status=None, error="", success=False, rate_limited_until=None, down=False):
    if not getattr(config, "pk", None):
        return
    now = timezone.now()
    updates = {"last_checked_at": now}
    if success:
        updates.update(health_status=ProviderConfig.HEALTH_HEALTHY, config_valid=True, last_error="", last_success_at=now, rate_limited_until=None)
    elif down:
        updates.update(health_status=ProviderConfig.HEALTH_DOWN, config_valid=False, last_error=error)
    elif rate_limited_until:
        updates.update(health_status=ProviderConfig.HEALTH_RATE_LIMITED, last_error=error, rate_limited_until=rate_limited_until)
    elif status:
        updates.update(health_status=status, last_error=error)
    ProviderConfig.objects.filter(pk=config.pk).update(**updates)


def _quota_settle(action, pk, tz_name):
    """Settle a reservation without ever masking the provider outcome.

    A quota bookkeeping hiccup after the provider has answered must not turn
    an accepted send into a caller-visible failure (or vice versa); the
    attempt row already records what the provider said.
    """
    try:
        if action == "confirm":
            ProviderConfig.confirm_quota(pk, tz_name)
        else:
            ProviderConfig.release_quota(pk, tz_name)
    except Exception:
        logger.exception("Quota settle (%s) failed for provider %s", action, pk)


def _sync_notification(delivery, outcome_status, error=""):
    notification = delivery.notification
    if notification is None:
        return
    if outcome_status == EmailDelivery.ACCEPTED:
        notification.mark_sent()
    elif outcome_status in (EmailDelivery.REJECTED, EmailDelivery.FAILED):
        notification.record_failure(error or delivery.last_error, permanent=True)
    elif error:
        Notification.objects.filter(pk=notification.pk).update(last_error=str(error)[:2000], updated_at=timezone.now())


def _claim(delivery, ignore_schedule=False, force=False):
    """Move the row to processing under lock. Returns (delivery, cached_outcome_or_None)."""
    with transaction.atomic():
        row = (
            EmailDelivery.objects.select_for_update()
            .filter(pk=delivery.pk)
            .first()
        )
        if row is None:
            return delivery, DeliveryOutcome(status=EmailDelivery.FAILED, category="not_found", delivery_uuid=str(delivery.delivery_uuid))
        now = timezone.now()
        if row.status in (EmailDelivery.ACCEPTED, EmailDelivery.DELIVERED):
            return row, DeliveryOutcome(accepted=True, status=row.status, provider_kind=row.provider.kind if row.provider_id else "", provider_message_id=row.provider_message_id, delivery_uuid=str(row.delivery_uuid))
        if row.status in (EmailDelivery.FAILED, EmailDelivery.BOUNCED, EmailDelivery.REJECTED) and not force:
            return row, DeliveryOutcome(status=row.status, category=row.error_category, delivery_uuid=str(row.delivery_uuid), error_message=row.last_error)
        if row.status == EmailDelivery.UNKNOWN and not force:
            return row, DeliveryOutcome(status=row.status, category=UNCERTAIN, delivery_uuid=str(row.delivery_uuid), error_message=row.last_error)
        if row.status == EmailDelivery.PROCESSING and not force:
            started = row.processing_started_at or row.updated_at
            timeout = getattr(settings, "EMAIL_PROVIDER_TIMEOUT", settings.EMAIL_TIMEOUT) + 120
            if started and now - started < timedelta(seconds=timeout):
                return row, DeliveryOutcome(status=row.status, category="processing", delivery_uuid=str(row.delivery_uuid))
            # Stale processing row (worker died mid-send): reclaim it.
        if not ignore_schedule and not force and row.next_attempt_at and row.next_attempt_at > now:
            return row, DeliveryOutcome(status=row.status or EmailDelivery.DEFERRED, category="not_due", delivery_uuid=str(row.delivery_uuid))
        row.status = EmailDelivery.PROCESSING
        row.attempts += 1
        row.processing_started_at = now
        row.save(update_fields=["status", "attempts", "processing_started_at", "updated_at"])
        return row, None


def _record_attempt(delivery, config, number, started, result, http_status=None, provider_message_id="", error_category="", error_detail="", is_fallback=False):
    return EmailDeliveryAttempt.objects.create(
        delivery=delivery,
        provider=config if getattr(config, "pk", None) else None,
        provider_kind=getattr(config, "kind", "") or "",
        attempt_number=number,
        started_at=started,
        finished_at=timezone.now(),
        http_status=http_status,
        provider_message_id=provider_message_id or "",
        result=result,
        error_category=error_category or "",
        error_detail=sanitize_error(error_detail, getattr(config, "secret_values", ())),
        is_fallback=is_fallback,
    )


def deliver(delivery, ignore_schedule=False, force=False):
    """Process one delivery now (synchronous HTTPS submission on Render Free).

    Never raises for provider failures; the outcome carries the result.
    """
    delivery, cached = _claim(delivery, ignore_schedule=ignore_schedule, force=force)
    if cached is not None:
        return cached

    setting = EmailSetting.get_solo()
    tz_name = setting.quota_timezone or "Asia/Dhaka"
    timeout = getattr(settings, "EMAIL_PROVIDER_TIMEOUT", None) or getattr(settings, "EMAIL_TIMEOUT", 15)
    candidates = ordered_candidates(setting, tz_name)
    message = normalized_message(delivery)
    fallback_allowed = bool(setting.fallback_enabled)
    if setting.strategy == EmailSetting.SINGLE and not fallback_allowed:
        cap = 1
    elif not fallback_allowed:
        cap = 1
    else:
        cap = max(1, setting.max_provider_attempts or 1)

    now = timezone.now()
    if not candidates:
        # Nothing eligible (all disabled / invalid / quota-exhausted / down).
        reset_at = None
        for provider in _all_providers(setting):
            if provider.pk:
                candidate_reset = provider.next_quota_reset_at(tz_name, now)
                if candidate_reset and (reset_at is None or candidate_reset < reset_at):
                    reset_at = candidate_reset
        attempts = delivery.attempts
        exhausted_rounds = attempts >= (delivery.max_attempts or 1)
        delivery.status = EmailDelivery.FAILED if exhausted_rounds else EmailDelivery.DEFERRED
        delivery.error_category = "quota" if any(p.enabled for p in _all_providers(setting)) else "configuration"
        delivery.last_error = "No eligible email provider (disabled, invalid configuration, down, or quota exhausted)."
        delivery.next_attempt_at = reset_at or (now + backoff_for(attempts))
        if exhausted_rounds:
            delivery.failed_at = now
        delivery.save(update_fields=["status", "error_category", "last_error", "next_attempt_at", "failed_at", "updated_at"])
        outcome = DeliveryOutcome(status=delivery.status, category=delivery.error_category, delivery_uuid=str(delivery.delivery_uuid), error_message=delivery.last_error)
        _sync_notification(delivery, delivery.status, delivery.last_error)
        return outcome

    provider_attempts = 0
    last_category = ""
    last_error = ""
    saw_permanent_provider = False
    base_attempt_number = EmailDeliveryAttempt.objects.filter(delivery=delivery).count()
    last_config = None

    for config in candidates:
        if provider_attempts >= cap:
            break
        if not config.is_eligible(tz_name, timezone.now()):
            continue
        try:
            reserved = ProviderConfig.reserve_quota(config.pk, tz_name)
        except Exception:
            logger.exception("Quota reservation failed for provider %s; skipping it this round", config.kind)
            continue
        if not reserved:
            continue
        provider_attempts += 1
        last_config = config
        is_fallback = provider_attempts > 1
        started = timezone.now()
        try:
            provider = get_provider(config, timeout=timeout)
            result = provider.send(message)
        except Exception as exc:  # adapter bug / unexpected transport shape
            logger.exception("Email provider %s raised unexpectedly for delivery %s", config.kind, delivery.delivery_uuid)
            from .email_providers import ProviderResult

            result = ProviderResult(accepted=False, category=TEMPORARY, error_message=sanitize_error(str(exc), config.secret_values))
        category = result.category or ( "accepted" if result.accepted else TEMPORARY)
        secrets = getattr(config, "secret_values", ())
        error_text = sanitize_error(result.error_message or "", secrets)

        if result.accepted:
            _quota_settle("confirm", config.pk, tz_name)
            _record_attempt(delivery, config, base_attempt_number + provider_attempts, started, EmailDeliveryAttempt.ACCEPTED,
                            http_status=result.http_status, provider_message_id=result.provider_message_id, is_fallback=is_fallback)
            _touch_provider(config, tz_name, success=True)
            delivery.status = EmailDelivery.ACCEPTED
            delivery.provider = config if config.pk else None
            delivery.integration_type = config.integration_type
            delivery.provider_message_id = result.provider_message_id or ""
            delivery.accepted_at = timezone.now()
            delivery.error_category = ""
            delivery.last_error = ""
            delivery.save(update_fields=[
                "status", "provider", "integration_type", "provider_message_id",
                "accepted_at", "error_category", "last_error", "updated_at",
            ])
            outcome = DeliveryOutcome(accepted=True, status=delivery.status, category="accepted", provider_kind=config.kind, provider_message_id=result.provider_message_id, delivery_uuid=str(delivery.delivery_uuid))
            _sync_notification(delivery, delivery.status)
            logger.info("Email delivery %s accepted by %s.", delivery.delivery_uuid, config.kind)
            return outcome

        last_category = category
        last_error = error_text or category

        if category == UNCERTAIN:
            # Possibly accepted by the provider: keep the quota consumed and
            # do not try another provider (duplicate risk).
            _quota_settle("confirm", config.pk, tz_name)
            _record_attempt(delivery, config, base_attempt_number + provider_attempts, started, EmailDeliveryAttempt.UNCERTAIN,
                            http_status=result.http_status, error_category=category, error_detail=error_text, is_fallback=is_fallback)
            _touch_provider(config, tz_name, status=ProviderConfig.HEALTH_DEGRADED, error=error_text)
            delivery.status = EmailDelivery.UNKNOWN
            delivery.provider = config if config.pk else None
            delivery.integration_type = config.integration_type
            delivery.error_category = category
            delivery.last_error = error_text or "Provider outcome unknown (timeout after submission)."
            delivery.next_attempt_at = timezone.now() + backoff_for(delivery.attempts)
            delivery.save(update_fields=["status", "provider", "integration_type", "error_category", "last_error", "next_attempt_at", "updated_at"])
            outcome = DeliveryOutcome(status=delivery.status, category=category, provider_kind=config.kind, delivery_uuid=str(delivery.delivery_uuid), error_message=delivery.last_error)
            _sync_notification(delivery, delivery.status, delivery.last_error)
            logger.warning("Email delivery %s outcome unknown via %s: %s", delivery.delivery_uuid, config.kind, error_text)
            if setting.allow_uncertain_fallback and fallback_allowed and provider_attempts < cap:
                # Explicit admin opt-in only.
                continue
            return outcome

        # Every remaining category definitively did not accept the message.
        _quota_settle("release", config.pk, tz_name)
        attempt_result = (
            EmailDeliveryAttempt.PERMANENT
            if category in PERMANENT or category == PERMANENT_PROVIDER or category == CONFIGURATION
            else EmailDeliveryAttempt.TEMPORARY
        )
        _record_attempt(delivery, config, base_attempt_number + provider_attempts, started, attempt_result,
                        http_status=result.http_status, error_category=category, error_detail=error_text, is_fallback=is_fallback)

        if category == RATE_LIMITED:
            retry_seconds = result.retry_after_seconds or int(backoff_for(delivery.attempts).total_seconds())
            until = timezone.now() + timedelta(seconds=max(1, retry_seconds))
            _touch_provider(config, tz_name, error=error_text, rate_limited_until=until)
            if fallback_allowed:
                continue
            break

        if category in PERMANENT:
            _touch_provider(config, tz_name, status=ProviderConfig.HEALTH_DEGRADED, error=error_text)
            delivery.status = EmailDelivery.REJECTED if category == "permanent_recipient" else EmailDelivery.FAILED
            delivery.provider = config if config.pk else None
            delivery.integration_type = config.integration_type
            delivery.error_category = category
            delivery.last_error = error_text
            delivery.failed_at = timezone.now()
            delivery.save(update_fields=["status", "provider", "integration_type", "error_category", "last_error", "failed_at", "updated_at"])
            outcome = DeliveryOutcome(status=delivery.status, category=category, provider_kind=config.kind, delivery_uuid=str(delivery.delivery_uuid), error_message=error_text)
            _sync_notification(delivery, delivery.status, error_text)
            logger.warning("Email delivery %s permanently failed via %s (%s): %s", delivery.delivery_uuid, config.kind, category, error_text)
            return outcome

        if category in (PERMANENT_PROVIDER, CONFIGURATION):
            saw_permanent_provider = True
            _touch_provider(config, tz_name, error=error_text, down=True)
            if fallback_allowed:
                continue
            break

        # Temporary failure.
        _touch_provider(config, tz_name, status=ProviderConfig.HEALTH_DEGRADED, error=error_text)
        if fallback_allowed and provider_attempts < cap:
            continue
        break

    # No provider accepted. Schedule a bounded retry or give up visibly.
    exhausted = delivery.attempts >= (delivery.max_attempts or 1)
    if last_config is not None and getattr(last_config, "pk", None):
        delivery.provider = last_config
        delivery.integration_type = last_config.integration_type
    delivery.error_category = last_category or TEMPORARY
    delivery.last_error = last_error or "All eligible providers failed temporarily."
    if exhausted:
        delivery.status = EmailDelivery.FAILED
        delivery.failed_at = timezone.now()
    else:
        delivery.status = EmailDelivery.RETRYING
        delivery.next_attempt_at = timezone.now() + backoff_for(delivery.attempts)
    delivery.save(update_fields=["status", "provider", "integration_type", "error_category", "last_error", "next_attempt_at", "failed_at", "updated_at"])
    outcome = DeliveryOutcome(status=delivery.status, category=delivery.error_category, delivery_uuid=str(delivery.delivery_uuid), error_message=delivery.last_error)
    _sync_notification(delivery, delivery.status, delivery.last_error)
    logger.warning(
        "Email delivery %s not accepted (category=%s, provider_permanent=%s): %s",
        delivery.delivery_uuid, delivery.error_category, saw_permanent_provider, delivery.last_error,
    )
    return outcome
