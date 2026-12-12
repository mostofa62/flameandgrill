# Email system — multi-provider delivery in Flame & Grill

Everything lives inside the existing project, in the existing **`notifications`**
Django app (no new app, no new project, no Redis/Celery, no new Python
dependency — provider HTTP calls use the standard library over HTTPS).
The existing `Notification` outbox remains the retry schedule for queued
transactional mail; a linked `EmailDelivery` row records the provider-level
lifecycle (strategy choice, quota, attempts, provider message id) and
`EmailDeliveryAttempt` rows record every submission.

## Why REST APIs are the default here

Render's Free web services block outbound SMTP on ports **25, 465 and 587**
(port 25 is blocked on every plan). Blocked connections usually *time out*
rather than failing fast, which looks like a provider outage. HTTPS APIs
(port 443) work on Free. SMTP stays available as an optional provider for
paid/non-Render hosting (465 implicit TLS or 587 STARTTLS; never 25 on Render).

## Layout

| Piece | File |
| --- | --- |
| Provider/delivery models, quota windows | `notifications/models.py` |
| Provider adapters (Mailjet, Mailtrap, Brevo, Gmail, SMTP, console) | `notifications/email_providers/` |
| Selection strategies, quota reservation, fallback rules | `notifications/dispatcher.py` |
| Django mail backend (`send_mail` etc.) | `notifications/backends.py` |
| Queued-workflow recording (orders, reset, OTP, welcome) | `notifications/outbox.py` |
| Worker tasks + retry sweeps | `notifications/tasks.py` |
| Scheduler/task run logs (admin-readable outcomes) | `notifications/task_logs.py`, `EmailTaskLog` model/admin |
| Webhook endpoints | `notifications/webhooks.py`, `notifications/urls.py` |
| Queue/provider health | `notifications/health.py` |
| Admin (providers, settings, deliveries, dashboard) | `notifications/admin.py` |
| Commands | `dispatch_notifications`, `dispatch_email_deliveries`, `email_health` |

## Provider setup

For each provider: create the account, **verify the sending domain/sender in
the provider dashboard** (every provider rejects mail from unverified
senders), then in **Admin → Email providers** open the row, enable it, set
sender email/name, priority, credentials (write-only boxes — blank keeps the
saved value, typing replaces it, and each **Clear saved …** checkbox removes
it; the *Credential state* line and the list's Credentials column show
saved/environment/not-set without ever displaying a value, and the boxes use
`autocomplete="new-password"` so browsers don't refill them with a saved
login password) and the **internal quotas from your real plan** (hourly/daily/
monthly; blank = no internal limit; `safety_margin_percent` leaves headroom).
Run **Test provider connection**, then the row's **Send test email** page.

| Provider | Endpoint | Auth | Sender requirement | Quota notes |
| --- | --- | --- | --- | --- |
| Mailjet | `POST https://api.mailjet.com/v3.1/send` | Basic: API key + secret key | Sender must be validated/active in Mailjet | HTTP 429 when rate-limited (honours `Retry-After`); figures unpublished — set your internal quota from your account |
| Mailtrap | `POST https://send.api.mailtrap.io/api/send` (transactional stream) | `Authorization: Bearer <token>` (also sent as `Api-Token`) | Verified sending domain; `from` must be on it | Use the transactional tier's limits from your Mailtrap dashboard; no account-ping endpoint exists, so verify with the test-email action |
| Brevo | `POST https://api.brevo.com/v3/smtp/email` | `api-key` header | Registered/verified sender (or authenticated domain) | Daily credits/quotas come from your Brevo plan; the dispatcher never assumes a number |
| Google Gmail | `POST https://gmail.googleapis.com/gmail/v1/users/{sender}/messages/send` | OAuth2 refresh-token flow (`auth/gmail.send` scope) | `sender_email` must be the Google account that authorized the refresh token (or an alias it may send as) | Gmail API quotas/units apply; set the internal quota from your Google Cloud project limits |

Environment fallback: if a DB credential field is blank, these Render env
vars are used instead — `MAILJET_API_KEY`, `MAILJET_API_SECRET`,
`MAILTRAP_API_TOKEN`, `BREVO_API_KEY`, `GOOGLE_CLIENT_ID`,
`GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN`. Prefer the admin fields; env vars are
for provisioning without opening the admin.

### Google Gmail setup (OAuth2)

Gmail has no API-key sending mode; it uses OAuth2. One-time setup:

1. In Google Cloud Console: create/select a project, **enable the Gmail API**,
   configure the OAuth consent screen, and create an **OAuth client** (Desktop
   app type is easiest for a refresh token).
2. As the sending Google account, authorize scope
   `https://www.googleapis.com/auth/gmail.send` once (e.g. via Google's OAuth2
   playground or a small local script) and keep the resulting **refresh token**
   secret — it lives in the Gmail provider row's `API token` field (or
   `GOOGLE_REFRESH_TOKEN`).
3. In the Gmail provider row: **API key** = OAuth client ID, **API secret** =
   OAuth client secret, **API token** = refresh token, **Sender email** = the
   authorized account. Enable, set your internal daily quota, then use the
   test sender below. Note Gmail API sending quotas (per-minute/per-day units)
   are enforced by Google — keep the internal quota at or below them. Gmail
   provides no delivery webhooks, so Gmail deliveries stay `accepted`.

> After deploying migrations `0005`–`0006`: providers start **disabled**
> (Gmail included), otherwise the console provider is enabled (dev behaviour,
> now visible in attempt history as `console`). Enable an API provider and
> disable console in production before relying on mail.

### Separate SMTP setting (first-class, not a fallback)

**Admin → Email settings → SMTP server** stays a separate, primary SMTP
configuration: when its mode is *Actual* and host/from/password are complete,
that server joins provider selection directly at priority 50 (alongside API
providers and the chosen strategy) and replaces the SMTP provider *row*, so
the two SMTP configs can never drift. Turn the separate setting to Console
to use the SMTP provider row instead (e.g. to quota-limit SMTP). On Render
Free this path still cannot connect (ports 25/465/587 blocked) — use an API
provider there; on paid/other hosting it is a normal transport.

## Delivery strategies (Admin → Email settings)

| Strategy | Behaviour |
| --- | --- |
| Single provider | Only the chosen provider. Nothing else is tried unless **Fallback** is also on. |
| Priority-based fallback | Lowest priority number first; on a fallback-safe failure, the next eligible provider. |
| Quota-aware | Skips exhausted providers; prefers the most remaining internal quota, then priority. |
| Round-robin | Rotates the starting provider per delivery (persisted counter). |
| Least-used | Lowest used/quota ratio first, then priority. |
| Combined | Least-used first, then most remaining, then priority; fallback within the round. |

Safety rules in every strategy: disabled/invalid/down/rate-limited providers
are never selected; configured quotas are never exceeded (reservation happens
under a database row lock *before* submission); **permanent recipient/message
failures never fall back**; **timeouts never fall back blindly** — the delivery
is parked as `unknown` (quota conservatively consumed) for inspection,
because the provider may already have accepted that message. Turning on
*allow uncertain fallback* in Email settings is the only override, and it can
duplicate mail. `max_provider_attempts` caps providers tried per round;
rounds retry with exponential backoff + jitter up to the delivery's
`max_attempts`, then fail visibly.

Failure classification: HTTP 5xx / connect errors → temporary (fallback-safe);
429 → rate-limited (provider parked until `Retry-After`/backoff); 401/403 and
unverified-sender rejections → provider-permanent (fallback-safe, provider
marked down until an admin test-connection succeeds); invalid recipient →
rejected, no retry; request timeouts → uncertain.

## Quotas

Windows reset lazily against `quota_timezone` (default `Asia/Dhaka`, editable
in Email settings — no redeploy). Counters track used vs reserved per provider
row; reservations are made atomically (`SELECT ... FOR UPDATE`, Postgres row
lock — multiple Gunicorn workers cannot spend the same slot), released on
definitive failure, and converted to used on acceptance or uncertain
outcomes. Failed requests therefore do not burn quota, except the
conservative uncertain case. Admins can adjust the used counters manually on
the provider row. When every provider is quota-exhausted, deliveries become
`deferred` until the earliest window reset and stay visible in the admin.

## Workflows and deduplication

| Event | Category | Deduplication |
| --- | --- | --- |
| Order placed (`queue_order_confirmation`) | `order_confirmation` | One delivery per order (`order_confirmation:<order pk>`); repeat calls return the first message |
| Password reset (custom `PasswordResetRequestForm`) | `password_reset` | One per request (each carries a fresh token); HTML part stored when a template supplies one |
| Password-change OTP code | `password_change_code` | One per issued code |
| Registration | `welcome` | One per user (`welcome:<user pk>`), queued on commit — mail failure never breaks signup |
| `django.core.mail` (`send_mail`, `EmailMessage`, …) | from `X-FG-Email-Category` header, else `general` | Optional `X-FG-Business-Key` header dedupes |

There was no email-verification flow in the project to integrate (accounts
are usable immediately); the `verification` category exists for future use.
Order confirmation runs on `transaction.on_commit`, so a rollback erases no
mail and a mail failure never rolls back an order.

## Webhooks (actual delivery status)

Register these URLs in each provider dashboard (HTTPS, production domain):

| Provider | URL | Auth you configure | Events mapped |
| --- | --- | --- | --- |
| Mailjet | `https://YOUR.DOMAIN/email/webhooks/mailjet/` | Basic auth in the callback URL: `https://<any-user>:<webhook_secret>@…` (set Event types: sent, bounce, blocked, spam, open, click, unsub) | `sent` → delivered (destination accepted), `bounce` → bounced (soft → deferred), `blocked` → rejected; open/click/unsub recorded only |
| Mailtrap | `https://YOUR.DOMAIN/email/webhooks/mailtrap/` | Signing secret shown when the webhook is created → provider row `webhook_secret` (HMAC-SHA256 `Mailtrap-Signature` verified here) | `delivery` → delivered, `bounce` → bounced, `soft bounce` → deferred, `reject`/`suspension` → rejected; open/click/spam recorded only |
| Brevo | `https://YOUR.DOMAIN/email/webhooks/brevo/` | Bearer token (webhook auth) equal to provider row `webhook_secret` | `delivered` → delivered, `request` → accepted, `hard_bounce` → bounced, `soft_bounce`/`deferred` → deferred, `blocked`/`invalid_email` → rejected, `error` → failed; opened/clicked recorded only |

Events are matched by provider message id or by the delivery UUID embedded
at send time (Mailjet `CustomId`, Mailtrap `custom_variables`, Brevo `tags`),
stored once (idempotent by fingerprint — duplicate deliveries return 200 with
`duplicates` counted), and never downgrade a delivered message. `accepted`
means the provider took the message; only a provider delivery event earns
`delivered`. If a secret is left blank the endpoint logs a warning and
accepts — set it before pointing a provider at production.

## Django Q: what actually runs

Audited, not assumed: the project uses **`django-q` 1.3.9** with the **ORM
broker** (`Q_CLUSTER["orm"] = "default"`, PostgreSQL — no Redis), `scheduler`
on inside `qcluster`, and two schedules seeded by migrations (notification
sweep every minute, task-log cleanup hourly) plus the delivery sweep added
by migration `0005`.

On Render Free there is no Background Worker type, so `start.sh` runs
`python manage.py qcluster` **once**, bundled in the web service next to
Gunicorn (paid plans: move it to a worker and set `RUN_QCLUSTER=false`).
Free services **sleep when idle** — qcluster, the scheduler and queued tasks
pause and resume on the next request. Critical mail therefore does **not**
depend on a worker being awake:

1. The request persists the `Notification` + `EmailDelivery` rows first.
2. If enqueueing fails, `hand_over` sends synchronously in the request.
   Mail sent through `django.core.mail` is always submitted synchronously
   (direct HTTPS API call) and recorded immediately.
3. Queued mail is picked up by qcluster when it is running; when the service
   is asleep nothing is lost — rows stay `pending` and resume on wake. A
   stopped/broken qcluster is visible as stale pending rows (below), never
   as silently “sent” mail.

Health (**Admin → Email deliveries → dashboard**, or
`python manage.py email_health`): sync mode, workers configured, last
finished task/sweep times, next sweep due, counts of pending/unknown
deliveries and failed tasks (24h). A recently finished task means a worker
ran recently — it is **not** a live heartbeat, and goes stale while the free
service sleeps.

### Reading what the scheduler actually did

Django-Q's own *Successful/Failed tasks* pages only say whether the Python
call threw. For "what actually happened", use **Admin → Email task logs**
(one row per sweep run and per delivery task): started/finished, duration,
status, and **due / enqueued / accepted / failed / deferred / unknown**
counts, with a per-item detail list (notification/delivery ids, recipient,
provider, resulting status, error category — never bodies or secrets).
The last 15 runs are also summarized on the email dashboard. The same
events are written to the application log (server logs on Render), e.g.
`Notification sweep (log 12): 3 due, 3 enqueued, 0 enqueue failure(s)`,
`Notification 8 sent to … via mailjet (delivery …)`, or
`Notification 8 … failed on attempt 2 of 5 [temporary] …`. A sweep with
nothing due logs a `skipped` run every minute — open any row to see its
detail list.

## Test email sender

**Admin → Email deliveries → *Compose & send a test email*** (also linked
from the dashboard and each provider row): pick **any** provider from the
dropdown (status shown: enabled/disabled, health, config validity —
disabled providers can be test-sent directly, bypassing strategy, which is
the pre-flight check before enabling one), enter recipient (plus optional
CC/BCC), subject, plain-text body and optional HTML body, or pick the
plain/HTML preset samples. Sending records a normal `test` delivery with
attempt history (counts against that provider's internal quota), writes an
*Admin test email* task-log row, and shows the result (accepted + provider
message ID, or the sanitized error) with a link to the delivery record.
Recent test emails are listed on the same page.

## Admin operations

- **Email providers** — enable/disable, priority, sender, quotas, health;
  actions: *Validate configuration*, *Test provider connection* (live ping
  where the provider offers one), per-row shortcut into the test sender.
- **Email settings** — strategy, single provider, fallback switches, quota
  timezone, and the separate SMTP server setting (see its dedicated
  section above; with no provider rows at all it is the only transport).
- **Email deliveries** — filter/search by status, category, provider,
  recipient, subject, provider message ID, delivery UUID; open a row for
  attempt/fallback history and errors. Actions: *Retry selected eligible
  deliveries* (accepted/delivered/bounced/rejected/unknown are skipped),
  *Retry UNKNOWN deliveries* (explicit, may duplicate — inspect the attempt
  first). The dashboard and test-sender links sit on this list.
- **Email task logs** — what each sweep/task run did (see above).
- **Notifications** — the original queue ledger; *resend* also re-queues the
  linked delivery unless it was already accepted/delivered.

## Environment variables

| Variable | Purpose |
| --- | --- |
| `MAILJET_API_KEY`, `MAILJET_API_SECRET` | Mailjet fallback credentials |
| `MAILTRAP_API_TOKEN` | Mailtrap fallback token |
| `BREVO_API_KEY` | Brevo fallback key |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` | Gmail OAuth2 fallback credentials |
| `EMAIL_PROVIDER_TIMEOUT` | Per-request timeout for provider HTTPS calls (default: `EMAIL_TIMEOUT`, 15) |
| `EMAIL_QUOTA_TIMEZONE` | Initial quota timezone (default `Asia/Dhaka`; the admin row wins afterwards) |
| `DEFAULT_FROM_EMAIL`, `EMAIL_TIMEOUT`, `NOTIFICATION_*` | Pre-existing mail settings, unchanged |

## Tests

Mocked transports only (no real mail):

```bash
DATABASE_URL=sqlite:///db.sqlite3 python manage.py test notifications
```

(On Windows PowerShell: `$env:DATABASE_URL="sqlite:///db.sqlite3"` first.)
The full project suite (88 tests) covers provider payloads/auth/responses
(Mailjet/Mailtrap/Brevo/Gmail/SMTP/console), dispatcher strategies incl. the
separate SMTP setting, quota reservation incl. a threaded concurrency check,
uncertain/permanent handling, the Django mail backend (`send_mail`,
`send_mass_mail`, HTML/attachments/CC/BCC/Reply-To),
registration/OTP/password-reset/order workflows, the admin test sender,
webhooks (signatures, idempotency, message-id matching), scheduler task
logs and queue health reporting.

## Troubleshooting

| Symptom | Where to look |
| --- | --- |
| Delivery `pending` for a long time | qcluster not running (see the dashboard's Django-Q section; check Render logs for `[Q]` lines and that the start command is `bash start.sh` exactly once) — or `Q_CLUSTER_SYNC=false` with no worker |
| Delivery `deferred` | Every enabled provider is out of internal quota, down, or rate-limited; the error text and provider rows say which, and `next_attempt_at` is the next quota reset |
| Delivery `unknown` | A provider call timed out after submission. Check the provider's dashboard/logs for the message before retrying (Admin action *Retry UNKNOWN…* can duplicate) |
| Delivery `rejected` | Permanent recipient/message error (see attempt history); fix the address/content — retrying as-is cannot succeed |
| Provider marked **down** | Last test/send got 401/403 or an unverified-sender rejection. Fix credentials/sender in the provider row, then *Test provider connection* |
| Mail “accepted by console” | Only the console provider is enabled — fine for local dev, never production |
| SMTP provider times out on Render Free | Expected: ports 25/465/587 are blocked on Free (and 25 everywhere). Use an API provider, or 465/587 on a paid instance |

## Limitations

- Exactly-once delivery across third-party APIs is impossible; the system
  guarantees at-most-once submission per round plus inspectable
  uncertainty, not a promise that no duplicate can ever occur after a
  timeout (that is why uncertain fallback defaults off).
- Order/OTP mail bodies are text templates today (providers receive both
  parts when an HTML body is stored; password-reset HTML is stored when a
  view supplies the template).
- Attachment sizes are bounded by what fits a JSON column row; keep
  transactional attachments small.
- Webhook delivery is best-effort per provider; without webhooks a delivery
  stays `accepted`, which is the honest state.
