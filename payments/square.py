from decimal import Decimal, ROUND_HALF_UP

from siteconfig.utils import get_site_settings

from .models import SquareTransaction, Transaction
from .utils import get_payment_settings


SQUARE_API_VERSION = "2024-06-04"
SQUARE_TIMEOUT_SECONDS = 20


class PaymentError(Exception):
    """A customer-safe payment failure message."""

    def __init__(self, message, raw_response=None, http_status=None):
        super().__init__(message)
        self.raw_response = raw_response or {}
        self.http_status = http_status


def amount_to_cents(amount):
    value = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return int(value * 100)


def _parse_http_error_body(raw_body):
    import json

    try:
        data = json.loads(raw_body)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _square_error_message(data, fallback):
    errors = data.get("errors") if isinstance(data, dict) else None
    if not isinstance(errors, list) or not errors:
        return fallback
    messages = []
    for error in errors:
        if not isinstance(error, dict):
            continue
        detail = (error.get("detail") or "").strip()
        code = (error.get("code") or "").strip()
        if detail:
            messages.append(detail)
        elif code:
            messages.append(code)
    return "; ".join(messages) or fallback


def create_square_payment(
    *,
    config,
    amount,
    currency,
    source_id,
    reference_id,
    idempotency_key,
    note="",
    timeout=SQUARE_TIMEOUT_SECONDS,
):
    """Charge a card nonce through Square's Payments API.

    Uses only the standard library so no extra dependency is needed.
    """
    import json
    from urllib import error as urllib_error
    from urllib import request as urllib_request

    if not config.get("configured"):
        raise PaymentError("Square card payments are not configured yet.")

    cents = amount_to_cents(amount)
    if cents <= 0:
        raise PaymentError("The order total must be greater than zero to pay by card.")

    payload = {
        "idempotency_key": idempotency_key,
        "source_id": source_id,
        "amount_money": {"amount": cents, "currency": (currency or "").upper()},
        "location_id": config["location_id"],
        "reference_id": reference_id,
        "autocomplete": True,
    }
    if note:
        payload["note"] = note[:500]

    request = urllib_request.Request(
        f"{config['api_base']}/v2/payments",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {config['access_token']}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Square-Version": SQUARE_API_VERSION,
        },
        method="POST",
    )
    try:
        with urllib_request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except ValueError:
            raise PaymentError("Square returned an unexpected response. Please try again.", raw)
    except urllib_error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        data = _parse_http_error_body(raw)
        message = _square_error_message(
            data, "Square declined the payment. Please check the card details and try again."
        )
        raise PaymentError(message, data, exc.code)
    except urllib_error.URLError:
        raise PaymentError(
            "Could not reach Square to process the card. Please check your connection and try again."
        )
    except TimeoutError:
        raise PaymentError("Square took too long to respond. Please try again.")

    payment = data.get("payment") if isinstance(data, dict) else None
    if not isinstance(payment, dict) or not payment.get("id"):
        raise PaymentError("Square did not confirm the payment. Please try again.", data)
    if payment.get("status") not in (None, "", "COMPLETED", "APPROVED"):
        raise PaymentError(
            _square_error_message(data, "Square did not approve the payment."), data
        )
    return payment


def create_cash_transaction(order):
    site = get_site_settings()
    return Transaction.objects.create(
        order=order,
        provider=Transaction.PROVIDER_CASH,
        status=Transaction.STATUS_PENDING,
        amount=order.subtotal,
        currency=site.currency,
    )


def charge_square_order(order, source_id):
    """Create the common + Square transaction rows and charge the card.

    The common Transaction row is created before the network call (pending), then
    completed or failed. Failed attempts stay recorded for audit.
    """
    site = get_site_settings()
    payment_settings = get_payment_settings()
    config = payment_settings.active_square_config()
    if not payment_settings.square_enabled or not config["configured"]:
        raise PaymentError("Square card payments are currently unavailable.")

    import uuid

    transaction = Transaction.objects.create(
        order=order,
        provider=Transaction.PROVIDER_SQUARE,
        status=Transaction.STATUS_PENDING,
        amount=order.subtotal,
        currency=site.currency,
    )
    idempotency_key = uuid.uuid4().hex
    square_tx = SquareTransaction.objects.create(
        transaction=transaction,
        environment=config["environment"],
        idempotency_key=idempotency_key,
        location_id=config["location_id"],
        status="PENDING",
    )

    try:
        payment = create_square_payment(
            config=config,
            amount=order.subtotal,
            currency=site.currency,
            source_id=source_id,
            reference_id=order.reference,
            idempotency_key=idempotency_key,
            note=order.note,
        )
    except PaymentError as exc:
        transaction.status = Transaction.STATUS_FAILED
        transaction.save(update_fields=["status", "updated_at"])
        square_tx.status = "FAILED"
        square_tx.raw_response = exc.raw_response or {}
        square_tx.save(update_fields=["status", "raw_response", "updated_at"])
        raise

    card_details = payment.get("card_details") or {}
    card = card_details.get("card") or {}
    square_payment_id = payment.get("id") or ""
    transaction.status = Transaction.STATUS_COMPLETED
    transaction.provider_reference = square_payment_id[:128]
    transaction.save(update_fields=["status", "provider_reference", "updated_at"])

    square_tx.square_payment_id = square_payment_id[:128]
    square_tx.square_order_id = (payment.get("order_id") or "")[:128]
    square_tx.location_id = (payment.get("location_id") or config["location_id"])[:128]
    square_tx.status = payment.get("status") or "COMPLETED"
    square_tx.card_brand = (card.get("card_brand") or "")[:64]
    square_tx.card_last4 = (card.get("last_4") or "")[:4]
    square_tx.receipt_url = payment.get("receipt_url") or ""
    square_tx.raw_response = payment
    square_tx.save()

    order.payment_status = order.PAYMENT_PAID
    order.save(update_fields=["payment_status", "updated_at"])
    return transaction, square_tx
