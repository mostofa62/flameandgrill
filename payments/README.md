# Payments app

Handles checkout payment methods, Square card credentials and transaction records.

Currently supported methods:

- **Cash** — customer pays the rider or counter; recorded as a pending common transaction.
- **Square card** — customer pays online through Square Web Payments SDK; charged through
  Square's Payments API.

Future gateways (for example Stripe) can add a provider value to `Transaction` and their own
one-to-one detail table, while reporting/shared order payment state stays in one ledger.

## Models

### `PaymentSetting` (singleton)

Edited at **Admin → Payment settings**.

| Field | Purpose |
| --- | --- |
| `cash_enabled` | Offer cash at checkout |
| `square_enabled` | Offer Square card payment at checkout |
| `square_environment` | `sandbox` or `live` — selects the active credential set and API host |
| `square_sandbox_application_id` | Public Square sandbox Application ID |
| `square_sandbox_access_token` | Secret Square sandbox Access Token |
| `square_sandbox_location_id` | Square sandbox Location ID |
| `square_live_application_id` | Public Square live Application ID |
| `square_live_access_token` | Secret Square live Access Token |
| `square_live_location_id` | Square live Location ID |

Validation rules:

- At least one of cash/Square must remain enabled.
- Square cannot be enabled unless the **active environment** has all three credentials
  (Application ID, Access Token, Location ID).
- Square is only offered at checkout when it is enabled and fully configured.

### Credential resolution: database over environment fallback

Each credential field uses this order:

1. The value saved in Admin → Payment settings.
2. The matching environment variable, when the admin field is blank.

Environment variables:

```dotenv
SQUARE_SANDBOX_APPLICATION_ID=
SQUARE_SANDBOX_ACCESS_TOKEN=
SQUARE_SANDBOX_LOCATION_ID=
SQUARE_LIVE_APPLICATION_ID=
SQUARE_LIVE_ACCESS_TOKEN=
SQUARE_LIVE_LOCATION_ID=
```

This means a deployment can start from `.env`, and credentials or sandbox/live mode can then be
changed in the admin without a redeploy. The browser only ever receives the public Application
ID and Location ID; the Access Token stays server-side.

API hosts used by `PaymentSetting.active_square_config()`:

- Sandbox: `https://connect.squareupsandbox.com`
- Live: `https://connect.squareup.com`

### `Transaction` (common ledger)

Shared by all payment providers:

- `order` — related name `transactions`
- `provider` — `cash` or `square`
- `status` — `pending`, `completed`, `failed`, `refunded`, `cancelled`
- `amount`, `currency`
- `reference` — generated internal transaction reference (`TXN-...`)
- `provider_reference` — gateway payment ID (Square payment ID)
- timestamps

Cash orders create one pending `Transaction`.

### `SquareTransaction` (gateway detail)

One-to-one with `Transaction` (`transaction.square`):

- `environment` — sandbox/live
- `idempotency_key` — sent to Square to prevent duplicate charges
- `square_payment_id`, `square_order_id`, `location_id`
- `status` — Square payment status, or `PENDING` / `FAILED` for local attempts
- `card_brand`, `card_last4`
- `receipt_url`
- `raw_response` — Square response JSON, including errors for troubleshooting

Both tables are available read-only in the admin; the Square detail appears inline on the
transaction page.

## Checkout flow

`foods.forms.CheckoutForm` builds payment choices from
`PaymentSetting.available_payment_methods()`. If the payments table has not been migrated yet,
checkout falls back to cash.

### Cash

1. Order and items are saved.
2. A pending `Transaction` (`provider=cash`) is created.
3. Cart is cleared and the customer is redirected to the order page.

### Square card

1. Checkout loads `https://web.squarecdn.com/v1/square.js` only when Square is usable.
2. The page receives public config (`applicationId`, `locationId`) from
   `PaymentSetting.square_sdk_config`.
3. Selecting card payment attaches a Square Card form to `#square-card-container`.
4. On submit, the browser tokenizes the card and stores the nonce in the hidden
   `square_nonce` field; the server charges that nonce (card data never reaches Django).
5. `payments.square.charge_square_order()`:
   - creates a pending `Transaction` and `SquareTransaction`,
   - calls `https://<api-host>/v2/payments` with amount in cents, currency, location ID,
     order reference, idempotency key and nonce,
   - on success marks the transaction `completed`, stores the Square payment details, and
     marks the order `payment_status = paid`,
   - on failure marks the transaction and Square detail `failed`, keeps the raw response,
     cancels the order, preserves the cart and returns the Square error to the checkout page.

`Order` also stores `payment_method` (`cash` / `square`) and `payment_status`
(`unpaid`, `paid`, `failed`, `refunded`). Order detail, invoice and admin show the payment
status.

## Configuring Square

1. Run migrations:

   ```bash
   python manage.py migrate
   ```

2. Open **Admin → Payment settings**.
3. Choose **Square environment**: Sandbox or Live.
4. Enter the Application ID, Access Token and Location ID for that environment (Square
   Developer Dashboard → your app). Or leave fields blank and use the matching env vars.
5. Enable **Square card payments** and save.
6. Test with Square sandbox test cards while in Sandbox.
7. Add live credentials and switch **Square environment** to Live when ready.

Each environment keeps its own credential set, so switching modes does not erase the other
set. Live charges are real money.

## Tests

`payments/tests.py` covers:

- environment fallback and database override
- available payment method filtering
- successful Square charge recording in both transaction tables
- failed Square charge recording and error propagation
- checkout payment choice filtering and requirement for a Square nonce

The Square API call is mocked in tests; no network or real credentials are needed.
