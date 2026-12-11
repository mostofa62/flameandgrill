# Flame & Grill Smokehouse

A Django food-ordering web app: browse dishes by category, add them to a session shopping
cart, and place a delivery order as a guest or a signed-in user. Menu, orders, site
branding, currency and mail delivery are all editable from the Django admin. Three apps:
`foods` for the menu, cart and orders, `users` for accounts, authentication and the
group-scoped admin lists, `notifications` for the order emails Django-Q sends.

## Stack

- Python 3.12, Django 4.2
- PostgreSQL (via `psycopg2`)
- `django-environ` for `.env` config
- `django-solo` for single-row site settings and mail settings
- Django-Q with its ORM broker for order emails, so no Redis server is needed
- ReportLab for the order invoice PDF (pure Python)
- WhiteNoise for static files, Gunicorn on Render

## Quick start (host)

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then fill in DATABASE_URL or the POSTGRES_* values
python manage.py migrate
python manage.py seed_menu                # 5 categories, 16 dishes
python manage.py seed_groups              # customer + customer manager groups
python manage.py create_super_admin \
  --email owner@example.com --full-name "Owner Name" --phone 0412345678
python manage.py runserver
```

Site is on http://127.0.0.1:8000/ , admin on http://127.0.0.1:8000/admin/ .

Running this on a database that already has the tables from before the accounts app existed
needs one extra step first — see [Existing databases](#existing-databases).

To put rows in the Customers and Customer managers admin lists for the demo, run
`python manage.py seed_groups --demo` — see
[Groups and the admin lists](#groups-and-the-admin-lists).

## Configuration

Settings read `.env` from the project root (`flame_grill/settings.py`).

| Key | Purpose | Default |
| --- | --- | --- |
| `DATABASE_URL` (or `POSTGRES_URL`) | one database connection URL; preferred on Render/Neon | empty |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_PORT` | fallback credentials when no URL is set | `flameandgrill`, `postgres`, empty, `5432` |
| `DB_HOST` | fallback database host | `localhost` |
| `DB_CONN_MAX_AGE` | how long Django keeps a database connection open | `600` |
| `SITE_PATH_PREFIX` | path prefix Django prepends to generated URLs, e.g. `/flameandgrill` | empty |
| `DJANGO_SECRET_KEY` | secret key; required when `DEBUG=false` | insecure dev key |
| `DEBUG` | debug mode | `true` |
| `ALLOWED_HOSTS` | comma-separated hosts; Render's hostname is added automatically | `localhost,127.0.0.1` |
| `CSRF_TRUSTED_ORIGINS` | comma-separated https origins behind the proxy | empty |
| `Q_CLUSTER_SYNC` | run tasks inside the request instead of queueing them (local fallback) | `false` |
| `Q_CLUSTER_WORKERS` | worker processes started by `qcluster` | `2` |
| `RUN_QCLUSTER` | when set to `false`, `start.sh` runs only Gunicorn (paid worker mode) | `true` |
| `Q_CLUSTER_TIMEOUT`, `Q_CLUSTER_RETRY` | task timeout and broker retry window; retry must be larger | `300`, `360` |
| `Q_TASK_SUCCESS_RETENTION_HOURS` | how long Django-Q keeps finished successful task rows | `24` |
| `Q_TASK_FAILURE_RETENTION_HOURS` | how long Django-Q keeps finished failed task rows | `168` |
| `Q_TASK_CLEANUP_INTERVAL_HOURS` | hours between task-log cleanups; seeds the schedule once, then Admin → Scheduled tasks owns it | `1` |
| `NOTIFICATION_MAX_ATTEMPTS` | how many times one message may be tried | `5` |
| `NOTIFICATION_RETRY_BASE_SECONDS` | first wait, doubled on every later attempt; the sweep runs every minute | `60` |
| `NOTIFICATION_RETRY_MAX_SECONDS` | the wait ceiling | `3600` |
| `DEFAULT_FROM_EMAIL` | sender only until Email Settings holds a from address | dev address |

Django-Q stores queued tasks in PostgreSQL through its ORM broker, so there is no broker URL
and no Redis server. With `Q_CLUSTER_SYNC=false`, `python manage.py qcluster` processes the tasks
and runs the scheduler; on Render's free plan `start.sh` starts it alongside Gunicorn in the same
Web Service, and on a paid plan it can run as a Background Worker instead. Setting
`Q_CLUSTER_SYNC=true` (the `.env.example` local default) runs tasks inside the request and needs
no worker, but then the scheduled sweep has to be run by hand.

The retry values live in the environment rather than in the admin because they are about how hard
the queue tries, not what the customer reads. Each `Notification` row keeps its own copy of
`max_attempts`, so changing the number later does not rewrite what older messages were promised —
and *Notifications* in the admin shows what a row has actually used.

## URLs

| Path | View |
| --- | --- |
| `/` | menu home: hero, most-ordered, dishes grouped by category, `?q=` search |
| `/menu/<slug>/` | one category |
| `/dish/<slug>/` | dish detail with quantity + add to cart |
| `/cart/` | cart: update quantity, remove, empty |
| `/cart/add/<id>/`, `/cart/update/<id>/`, `/cart/remove/<id>/`, `/cart/clear/` | POST-only cart actions |
| `/checkout/` | order type, guest details, payment, creates the order |
| `/orders/` | signed-in user's orders, newest first: `?q=` search, `?per=` batch size, `?cursor=` + `?dir=` paging |
| `/orders/<reference>/` | single order confirmation |
| `/orders/<reference>/invoice.pdf` | the same order as a downloadable PDF invoice |
| `/accounts/login/`, `/accounts/register/`, `/accounts/logout/` | auth |
| `/accounts/profile/` | signed-in customer's own details: name, sign-in address, phone |
| `/accounts/password/change/` | new password + the emailed code (reached from the profile) + its `…/done/` page |
| `/accounts/password-reset/` | ask for a password link (also how a guest account gets one) |
| `/accounts/password-reset/<uid>/<token>/` | choose the password, reached from an emailed link |
| `/admin/` | admin panel |

## Signing in

Accounts live in their own `users` app, not in `foods`. `AUTH_USER_MODEL` is `users.User`
(`users/models.py`), an `AbstractBaseUser` whose `USERNAME_FIELD` is `email`, so `full_name`
and `phone` live on the account itself and there are no usernames and no `Profile` table.
The app also holds the login/register/profile views, forms and URLs, the auth backend, the group
definitions, the emailed password code, and its management commands.

`users/backends.py` (`EmailOrPhoneBackend`, the only entry in `AUTHENTICATION_BACKENDS`)
resolves the identifier typed into the sign-in box, so both the admin dashboard and
`/accounts/login/` accept:

- email, case-insensitive (`OWNER@flamegrill.com.au` works — `users/managers.py` and
  `User.save()` both fold the address to lowercase, so one identity per address)
- the phone saved on the account, in any spacing and with or without the `+880`
  / `+61` country code or trunk `0` — `0412345678`, `+61 412 345 678` and `61412345678`
  are the same number to the backend

Anything containing `@` is treated as an email and only ever matched against `email`, so a
phone number containing `@` can never be mistaken for an address.

Registration is email-only: `/accounts/register/` requires a well-formed address (`email` is
the only identity the account has), and an address already in use is rejected whatever case or
surrounding spaces it was typed in — `User.clean()` folds it to lowercase before the
uniqueness check — the same fold `save()` applies — so a duplicate can't slip past validation
and fail on the unique index instead. Full name and phone stay optional.

An address left behind by a **guest order** is the exception: that account exists but nobody
has ever given it a password, so registering with it claims it instead of refusing it.
`RegisterForm.clean_email` (`users/forms.py`) tells those two apart with
`User.is_provisional` — no usable password — and `clean()` then saves over the existing row,
which is what keeps the orders already placed under that address with the person placing them.
A real account still gets "An account already uses this address."

The password is always checked by `ModelBackend`, so a resolved identifier grants nothing
without the right password. Two accounts sharing one phone number resolve to the lower
primary key, so keep numbers unique. The admin sign-in box uses `AdminSignInForm`
(`users/forms.py`), wired up in `users/apps.py:ready()` as `admin.site.login_form`, and the
storefront box is `StyledAuthenticationForm` in the same file — both worded the same way and
both show an example phone number from the site's current country (see
[Phone numbers](#phone-numbers-follow-the-sites-country)).

`/accounts/profile/` (`users/views.profile`, `@login_required`) is the customer's own account
page: `ProfileForm` (`users/forms.py`) edits the same three fields sign-up collected —
`full_name`, `email`, `phone` — and the phone goes through the site's current rule like every
other form. Changing the address changes how you sign in, so `ProfileForm.clean_email` refuses
one that another account already holds (case-insensitive, same fold as `User.save()`) and names
the account it collides with. The page also lists the order count, join date and last visit, and
holds the entry point to `/accounts/password/change/`.

The change-password page asks for **an emailed code, never the old password** — see
[Changing a password by emailed code](#changing-a-password-by-emailed-code). The project's own
view (`users/views.password_change`) handles it, and the templates are named
`registration/customer_password_change_*.html` rather than Django's defaults because
`templates/` is searched before the admin's own copies, and the admin header's "Change password"
link still uses Django's form with its current-password field.

Every password box on the site — sign-up, storefront sign-in, the change-password page, the
reset steps, admin sign-in and the admin's password-change page — gets a show/hide eye button
from `static/js/password-toggle.js`, loaded by `templates/base.html` and by the
`templates/admin/base_site.html` override. It is progressive enhancement: with JavaScript off
the fields are ordinary password inputs.

`User` (`full_name`, `phone`) also prefills name, email and phone on `/checkout/`.

## Phone numbers follow the site's country

`users/phones.py` keeps one rule per market and picks the active one from
`SiteSetting.currency` — the same admin row that chooses the ৳ or $ symbol, so switching the
store to Australia switches the phone validation with it and needs no code change.

| Currency | Country | Accepted (national or international, any spacing) | Stored as |
| --- | --- | --- | --- |
| `BDT` | Bangladesh | `01712345678`, `+880 1712 345678`, `008801712345678` | `01712345678` |
| `AUD` | Australia | `0412345678`, `+61 412 345 678`, `0061412345678` | `0412345678` |

Anything that is not a number for the current country is rejected with a message naming that
country and its example format, and the field's placeholder and help text come from the same
rule. `PhoneRuleMixin` applies it to `/accounts/register/` (where a number stays optional —
blank is still blank) and to `/checkout/` (where it is required).

Deliberately *not* a model validator: a manager editing an order after the site switches
currency should still be able to save the number the customer gave. Sign-in is lenient too —
`comparable_digits()` strips whichever country code is present, so a Bangladeshi number saved
before the switch still signs in afterwards.

## Changing a password by emailed code

The storefront no longer asks for the old password: typing it proves nothing to whoever can read
the mailbox, and it shuts out the accounts a guest order leaves behind with no password ever set.
`/accounts/password/change/` emails a one-time code to the address on the account and checks that
instead.

`OtpSetting` — a django-solo row edited at **Admin → Users → Password code settings** — is the
whole feature, and it is read at the moment each rule matters, so a change takes effect without a
restart:

| Field | Default | What it controls |
| --- | --- | --- |
| `enabled` | on | Off leaves the page asking for the new password only: no code field, no asking button, nothing emailed and nothing checked. |
| `code_length` | 6 | digits in the code |
| `expires_minutes` | 5 | how long one code is accepted for |
| `resend_seconds` | 60 | wait between two codes for the same account (`0` means no wait) |
| `max_verify_attempts` | 5 | wrong entries a code survives before it is burnt |
| `max_sends_per_day` | 10 | codes one account may be sent in a rolling 24 hours |

The page is two submits. **Email me a code** posts a form of its own
(`users/otp.send_change_password_code`), which writes an `OtpChallenge` row and hands the message
to the queue with `notifications.outbox.queue_otp_code()`. The second submit posts the code with
the new passwords, handled by `StorefrontPasswordChangeForm` — a `SetPasswordForm` with a `code`
field added, so the validators and the "type it again" match still come from Django. Asking too
often, or after the day's codes are gone, is answered with a sentence on the page rather than an
exception.

While a code is live the page counts it down: `static/js/code-countdown.js` ticks the minutes and
seconds and empties a bar beside them, turns it red inside the last minute and says "That code has
run out" at zero, and takes the "Ask again in 40s." note away — releasing **Send another code** —
the moment the interval is through. The server prints the same figures once, in
`registration/customer_password_change_form.html`, so a browser that runs no script still knows how
long it has; the script only keeps them honest after the first paint.

Only the salted hash is stored (`code_hash`), so the admin's **Password codes** list shows who
asked, how many tries are left, and whether a row is live, used or expired — never the digits.
Issuing a code closes any earlier one for that account, a code works once, a wrong entry spends one
of the tries, and an out-of-date or burnt row is closed instead of left to be counted again. The
code is checked only once both new passwords are usable, because a mistyped password should not
burn a code that cannot be re-sent for a minute.

**Where the digits are visible:** with *Email settings* on Console the whole message is written to
the application log (the web log in sync mode, the `qcluster` output otherwise — both land in
the same Render log on the free plan), which is how
this flow is debugged and how the checks read a code back. The code also sits in that `Notification` row's body
until the send succeeds — the same exposure a reset link has — so blanking or purging sent rows is
what closes it once real mail is switched on.

**Who can open it:** both pages need permissions on the `users` app, so they are superuser pages.
The seeded `manager` account carries menu permissions only and gets a 403 there, exactly as it
does on *Email settings*.

Unchanged by any of this: the admin's Users list (the Customers and Customer managers entries are
read-only lists), where setting a password on an account stays the plain admin form; the admin
header's own "Change password" page, which still asks a staff member for their current password;
and `/accounts/password-reset/`, which keeps sending a token link rather than a code.

## Groups and the admin lists

Two groups are seeded by `python manage.py seed_groups` (it re-runs safely):

| Group | Who gets it | What it allows |
| --- | --- | --- |
| `customer` | every account created through `/accounts/register/` (`users/groups.py:make_customer`) | storefront only — no admin access |
| `customer manager` | assigned by a superuser, or with `seed_groups --make-manager EMAIL` | admin sign-in limited to the food menu plus reading the customer list |

Each group has its own list on `/admin/`, built from a proxy model in `users/models.py`
(`Customer`, `CustomerManager`) and a read-only `ModelAdmin` in `users/admin.py` that
filters `User` by `groups__name`. So the menu shows:

| Admin entry | Rows it lists | Superuser | Customer manager |
| --- | --- | --- | --- |
| *Customers* | accounts in the `customer` group | yes | **yes** (`view_customer`) |
| *Customer managers* | staff accounts in the `customer manager` group | yes | no — 403 |
| *Users* | every account, full edit | yes | no |
| *Categories* / *Foods* | the menu | yes | yes, add/change/delete |

The lists are read-only: add, change and delete are refused, so accounts are still created
and edited under *Users*, which only a superuser can reach. The detail page deliberately
omits `password` from its field list — a read-only page would otherwise print the password
hash for anyone who can see the list. Orders are counted per row via the `orders` relation,
so the customer list doubles as a "who has ordered" view once there are orders.

`customer manager` holds exactly `view/add/change/delete` for `Category` and `Food` plus
`view_customer`, and nothing else: orders, guests, site settings, auth groups and the
*Customer managers* list return 403. `--make-manager` also sets `is_staff`, which is what
lets the account reach the admin at all; `is_superuser` stays off, so managers never inherit
permissions. Because the restriction is plain Django permissions, it is enforced by the admin
views themselves rather than by hiding links. To let managers read each other too, add one
tuple for `("users", "customermanager", ("view",))` to `MANAGER_PERMISSIONS` in
`users/groups.py` and re-run `seed_groups`.

### Demo accounts

`python manage.py seed_groups --demo` creates one staff manager (`manager@flamegrill.test`)
and four customers (`rahim@`, `nabila@`, `sabbir@`, `chloe@example.com`) so both lists have
rows to look at. They all share one password, `Demo#Grill77` (override with
`--demo-password`), and the command prints a warning to delete them before the site is
public. Re-running updates the names and group membership but never resets a password
someone has already changed. The demo accounts are not created by a plain `seed_groups` run
and are not part of the deployment start-up command.

## Data model

In the `foods` app (`foods/models.py`):

- `Category` — name, slug, description, image, `is_active`, `sort_order`
- `Food` — category, name, slug, description, price, image, prep time, `is_available`, `is_popular`
- `Order` — short unique `reference`, optional `user`, `full_name`, `email`, `phone`,
  `fulfillment_method` (delivery / takeaway / dine_in), `arrival_minutes`, `address`
  (delivery only), `payment_method` (cash), `note`,
  `status` (pending → confirmed → preparing → delivering → delivered / cancelled)
- `OrderItem` — order, food, `food_name` and `unit_price` snapshots, quantity
- `SiteSetting` — single row: `site_name`, `tagline`, `opening_hours`, `currency`

`Order.user` points at `settings.AUTH_USER_MODEL`, so guest orders keep working when nobody
is signed in (`SET_NULL`). The name, email and phone are copied onto the order at checkout,
and a guest order now also leaves an account behind — see
[Order emails](#order-emails-the-queue-and-retries).

In the `users` app (`users/models.py`):

- `User` — `AUTH_USER_MODEL`: unique lowercase `email` (the only identity), `full_name`,
  `phone`, `is_active`, `is_staff`, `date_joined`; replaces the default user and `Profile`
- `Customer`, `CustomerManager` — proxy models of `User` that only exist to give each group
  its own admin list and its own `view_*` permission
- `OtpSetting` — single row for the emailed change-password code: `enabled`, `code_length`,
  `expires_minutes`, `resend_seconds`, `max_verify_attempts`, `max_sends_per_day`
- `OtpChallenge` — one row per code sent: `user`, `purpose`, `code_hash` (never the digits),
  `expires_at`, `verify_attempts`, `consumed_at` (set when it is used, burnt, or closed after
  expiring), `created_at`

In the `notifications` app (`notifications/models.py`):

- `EmailSetting` — single row: `mode` (console or actual SMTP), `from_address`, `host`, `port`,
  `username`, `password`, `use_tls`, `use_ssl`
- `Notification` — one row per message the site owes: `channel` (email today, SMS later),
  `order` (empty for a password reset or a change-password code), `recipient`, `subject`, `body` (rendered when the message
  is asked for), `status` (pending / sent /
  failed), `attempts`, `max_attempts`, `last_error`, `next_attempt_at`, `sent_at`. It is both
  the record of what was sent and the plan for what happens if it was not

The cart lives in the session (`food_cart` key, `{food id: quantity}`). Sold-out dishes are
dropped from the cart the next time it is read. Prices are stored as entered; there is no
currency conversion.

## Fulfillment and payment

Checkout asks how the guest wants the food and collects the contact details — name, email
address and phone — alongside it, and the form only keeps the fields that make sense for that
choice (validated in `CheckoutForm.clean`, normalised so a takeaway order never stores an
address):

| Method | Required | Ignored | What the kitchen sees |
| --- | --- | --- | --- |
| Delivery | address | arrival time | rider route, pay cash on arrival |
| Takeaway | `arrival_minutes` | address | packed and ready by `scheduled_arrival` |
| Dine-in | `arrival_minutes` | address | table held for `scheduled_arrival` |

`arrival_minutes` is how far ahead the guest is coming (10 minutes to 4 hours);
`Order.scheduled_arrival` turns that into a local clock time for the kitchen, and the order
page shows it ("Ready to collect in about 30 minutes, around 21:45").

`payment_method` currently has one option, **Cash**, pre-selected from the model default and
paid to the rider or at the counter — nothing is charged in-app. Adding another provider means
one entry in `Order.PAYMENT_CHOICES`, and a real gateway means a new app rather than this
field.

The checkout form reveals the address or arrival block with a few lines of vanilla JS in the
template's `scripts` block; without JavaScript both blocks stay visible and the server-side
validation still rejects the wrong combination.

## Site settings and currency

Admin → *Site settings* controls the name, tagline and opening hours used in the header,
hero, footer and page titles, the currency — `BDT` (৳) or `AUD` ($) — and the batch sizes a
customer can pick on their order history (see
[Paging and searching the order history](#paging-and-searching-the-order-history)). The symbol comes
from `SiteSetting.currency_symbol` via `foods/context_processors.py`, so switching it
re-labels every price without a code change or restart. Default is `BDT` to match the
seeded menu; switch to `AUD` for the Australian launch.

`site_name` labels the admin panel too: `templates/admin/base_site.html` takes its header and
its browser-tab suffix from the same `site_settings` the storefront reads, and puts the
`static/images/logo.svg` mark to the left of the name — a 30px white chip, because the artwork is
dark and the header bar is blue in the light theme and near-black in the dark one. So renaming the
shop moves both halves at once and nothing says "Django administration" any more. The `|default:`
on each one is the fallback for a row saved with an empty name, which lands on Django's own wording.
The index page's own heading ("Site administration") is `admin.site.index_title`, a Python
attribute rather than template data, and stays as it is.

The same field also decides which mobile numbers the storefront accepts — see
[Phone numbers follow the site's country](#phone-numbers-follow-the-sites-country).
Mail has its own single row, *Email settings*, covered by
[Order emails](#order-emails-the-queue-and-retries).

## Paging and searching the order history

`/orders/` is a signed-in customer's own history, newest first. A toolbar above the list searches
it (`?q=` across the order reference, the billed name, the phone and every dish name) and picks how
many rows a page holds (`?per=`), and the two buttons under the list walk the rest of it.

The walk is by **cursor, not page number** (`foods/pagination.py`). A page number is a promise about
rows that may not exist yet: as soon as the customer orders again, every older row shifts one place
and page 3 is silently a different page, while a hand-typed `?page=9000` makes Postgres read nine
thousand rows to throw them away. So each link carries a signed token (`django.core.signing`, its
own salt) holding the *ordering key* of the row the window ended on — `created_at` plus `id`,
because two orders can share a second — and the next page asks for the rows strictly past it. One
indexed comparison per hop, and a token nobody can forge or deepen: a stale or tampered cursor falls
back to the newest page instead of erroring. Whether a direction still exists comes from fetching
`per_page + 1` rows and dropping the extra.

Because a cursor has no page numbers, the pager says where you are with the dates the window spans.
`q` and `per` ride along on every link — the helper rebuilds the query string from `request.GET`
minus `cursor`/`dir` — while the toolbar form itself never carries a cursor, so searching or
changing the batch size restarts the walk at the top. The helper hands back query strings rather
than URLs; the template builds the path with `{% url %}`, which keeps the routed `/flameandgrill`
prefix correct.

The batch sizes come from the same *Site settings* row as the name and the currency, under
**Order history page**: `order_page_sizes` is a comma-separated list (`10, 25, 50`) and
`order_page_default_size` is what a fresh `/orders/` shows. That list is both what the dropdown
offers and what `?per=` is matched against, so a query string can never ask for more rows than the
site is willing to render — an unknown `per` quietly becomes the default. `SiteSetting.parsed_page_sizes()`
sorts it, drops repeats and drops anything above `MAX_PAGE_SIZE` (200), so a mistyped `999999` or a
stray comma costs a choice rather than the page; `page_sizes` then falls back to `[10]` if the box is
emptied and `default_page_size` falls to the smallest listed size if the default is no longer there.
`SiteSetting.clean()` refuses a save whose default isn't one of the choices, so the admin is the only
place the mismatch could surface and it never reaches a customer. Save the row and the next page view
uses the new list — no restart, since `my_orders` reads the row per request like the currency does.

## The order invoice (PDF)

`/orders/<reference>/invoice.pdf` answers with an A4 PDF, reached from two places: the **Download
invoice (PDF)** button on the order page and an **Invoice** button on every row of *My orders*. The
bytes are drawn from the order on every request (`foods/invoice.py`) and nothing is written to disk:
a download a month later still matches the row, there is no file to clean up, and media storage
stays out of it.

The document carries what an order actually holds: the mark and the site name, reference, placed
date and status, who it is billed to, the delivery address or the collection time, the payment
method, one line per dish with quantity, unit price and line total, the subtotal as the total, and
the kitchen note. So the order reference *is* the document number and there is no invoice sequence,
no VAT line and no delivery charge — because none of those exist as columns. Turning it into a
formal tax invoice is first a decision about `Order`'s fields, not about the PDF.

How it is laid out, and why:

- **One A4 sheet.** 16mm margins, and the frame stops 20mm above the foot so nothing lands on the
  page band. A normal order fits one side; a long one flows to a second page with the dish header
  row repeated (`repeatRows=1`) and the page number drawn by `_page_footer`.
- **The storefront's own colours, kept light.** `CHARCOAL`, `MUTED`, `ASH`, `RULE`, `EMBER` and
  `GOLD` mirror the `:root` variables in `static/css/style.css`. Paper stays white: only the header
  rule, the table's underline and the grand total take ember, the label type and the page band take
  gold and muted brown, and the two washes behind the party block and the total row are `--ash`.
  Nothing prints a dark block, so the sheet costs almost no ink.
- **The logo comes from `logo.svg`.** That file is only a wrapper around one base64 PNG, so
  `_logo()` pulls it out, thumbnails it to 200px (17mm on paper is past 300dpi), saves it as a
  quality-82 JPEG and keeps it for the process. A lossless copy of that artwork would have made
  every invoice 57KB instead of 23KB. If the artwork is missing the invoice prints without it.
- **Amounts are right-aligned and grouped** (`$1,234.00`), so columns of totals read down the page.

Two things worth knowing before editing it:

- Access follows the order page, which is reachable by anyone holding the reference. That is on
  purpose — a guest who never signed in gets the invoice their confirmation email linked to.
- ReportLab's standard fonts are WinAnsi only, so `৳` has no glyph: `currency_prefix()` falls back
  to the code (`BDT 45.00`), and every string goes through `_text()`, which escapes `&` and `<`
  before a `Paragraph` sees them. A dish called "Fish & Chips <Large>" prints correctly; unescaped,
  it would break the document.

`reportlab` sits in `requirements.txt`, so Render installs it with the rest of the dependencies.
Pillow, which the logo step uses, is there too.

## Order emails, the queue and retries

A guest who orders leaves an email address behind, and the site now does two things with it.
`User.objects.provision()` (`users/managers.py`) holds that address in an account carrying the
name, phone and `customer` group — but with an unusable password, so nobody can sign in as them
until they set one. The order points at that account, which is why the shopper's `My orders`
list has today's order in it the first time they sign in.

The confirmation email (`notifications/templates/notifications/order_confirmation.txt`) lists the
dishes, the total, what the kitchen was told, a link to the order page and — only for an account
still without a password — a link to set one. That link is Django's own reset machinery, built by
`users/claims.py:claim_url`, so it expires after three days and stops working once used.
`/accounts/password-reset/` starts the same process from the sign-in page for anyone who lost the
email; the stock form is replaced by `PasswordResetRequestForm`, because Django's version
deliberately ignores accounts with no password set and those are exactly the ones that need help.
That form also replaces the way the message leaves: Django would have posted it inline in the
request, which prints in the **web** log and leaves no trace in the ledger. Its `send_mail()`
renders the same two templates and hands the result to `queue_password_reset()` instead, so a
reset link is a `Notification` row like any other mail — visible under Admin → *Notifications*
with no order against it, printed by `qcluster` (in the web service log on the free plan),
retried by the scheduled sweep. The token stays valid until the
password actually changes, so a late retry still sends a link that works.

A reset link in the ledger is a live login for up to three days, and the row's body is readable by
anyone with admin access to the panel or to the database — the same kind of exposure as the SMTP
password below. Purging sent rows, or blanking the body once a message goes out, is what closes it;
neither is built, because the resend action needs the body to still be there. A change-password
code has the same problem in a smaller shape: it is readable in the row until it is sent, then only
useful for `expires_minutes` (5 by default) and only once, because what the site keeps is the hash.

**Admin → *Email settings* decides where that mail goes.** The dropdown has two values:

| Mode | What happens |
| --- | --- |
| Console (default) | the message is written to the application log — nothing leaves the machine |
| Actual | sent through the SMTP server named in the same row |

Actual needs the from address, host, port, username, password and one of TLS (STARTTLS, port
587) or SSL (implicit, port 465); `EmailSettingForm` refuses to save the row without them, and
`notifications/backends.py:build_backend` falls back to the console with a warning rather than
dialling a half-configured server. The password box is write-only — it never redisplays the
stored value, an empty box on save means "keep what is there", and the page shows
"Password in the database: Saved" instead. It is kept in plain text because the sending process
has to hand it to the server on every send; anyone with read access to the database can therefore read
it, which is the trade the admin-editable design makes.

`EMAIL_BACKEND` is `notifications.backends.SiteEmailBackend`, which reads the row at the moment
mail leaves. Flipping the switch in the admin changes what the next message does, with no restart.
Every message reaches it through a `Notification` row: order confirmations, password resets and
change-password codes all take the same path, so the console output lands in one place whichever
process performs the send.

**Nothing is sent until it is written down.** Django-Q is configured in
`flame_grill/settings.py` (`Q_CLUSTER`) with its ORM broker, so queued tasks live in the same
PostgreSQL database as the rest of the site and no Redis server is involved. The queue works off
the ledger rather than off a retry counter living inside a task:

- checkout calls `queue_order_confirmation()` (`notifications/outbox.py`), which renders the
  email, stores it as a `Notification` row, and hands that row to the queue once the transaction
  commits — a worker starting a second early would send an order a rollback is about to erase
- the forgotten-password form calls `queue_password_reset()`, the same two steps with no order on
  the row; `record_message()` is where both of them write it down
- the change-password page goes through `users/otp.py`, which writes the `OtpChallenge` row and
  then calls `queue_otp_code()` to render `otp_code.txt` / `otp_code_subject.txt` and take the
  same walk — so with the email mode on Console the digits a customer needs appear in the
  application log next to the rest of the message. A send that only succeeds after the wait has
  run out delivers a code the site no longer accepts, which is the harmless direction for it to fail
- rendering happens at checkout, so a message that only leaves two hours later still tells the
  customer what they were told then; the row keeps the dishes, the total and the claim link
- the worker first *claims* the row (`notifications/tasks.py:deliver_notification`): in one
  locked transaction `attempts` goes up and `next_attempt_at` moves on by
  `NOTIFICATION_RETRY_BASE_SECONDS`, doubled per attempt and capped by
  `NOTIFICATION_RETRY_MAX_SECONDS`. That new deadline is also the lease — a second worker, or a
  sweep arriving mid-send, finds the row not due yet and leaves it alone
- the send then either marks the row `sent`, or records `last_error` and leaves it `pending` for
  the next wait; once `attempts` reaches `max_attempts` it becomes `failed` and stops
- Django-Q's scheduler runs `dispatch_due_notifications()` once a minute and hands every row
  whose wait has run out back to a worker — fifty at a time, so an outage that leaves a pile of
  overdue mail recovers in steps rather than in a burst
- if the queue cannot be reached, the enqueue is logged and the send is attempted in the request
  instead: losing a customer's order over a stopped queue would be the worse failure. The row
  is written either way, so the sweep finishes whatever that attempt cannot

So the waiting lives on the row and the scheduler only notices when a wait has run out — which is
why a restart, or a worker that was simply not running, loses nothing. No message waits inside a
broker.

**Django-Q's own task log is cleaned up.** Every finished job is written to Django-Q's task table,
which is what *Admin → Successful tasks* and *Failed tasks* list. `Q_CLUSTER["save_limit"]` only
trims successful rows by count (250) and never removes failed ones, so the log would otherwise grow
forever. `notifications/maintenance.py:purge_finished_tasks()` deletes finished rows by age, in
batches of 1,000 per `DELETE` so a first-run backlog stays cheap on a free-tier database.
Migration `notifications/0004_schedule_task_cleanup.py` registers a schedule that runs it
**once an hour by default** (`Q_TASK_CLEANUP_INTERVAL_HOURS`; use `24` for once a day), starting
at the next full hour after `migrate`. That environment value is read only when the schedule is
first seeded; the schedule row then appears under *Admin → Scheduled tasks* as **Django-Q task
log cleanup**, where its frequency and next run can be changed (for example to daily at 03:00)
without a deploy, and those edits survive redeploys. Each run applies a rolling window —
rows finished before `now − retention` go — so an hourly run at 19:00 with a 4-hour success
window removes everything finished before 15:00; the 20:00 run then removes the 15:00–16:00
batch, and so on. The retention windows are the `Q_TASK_SUCCESS_RETENTION_HOURS` and
`Q_TASK_FAILURE_RETENTION_HOURS` environment variables; a value of `0` clears every finished
row of that kind on the next run. Because the cleanup is a single scheduled task at a time, it
adds no meaningful load to the queue — and runs missed while a free service sleeps collapse
into one run on wake (`Q_CLUSTER_CATCH_UP=false`), not a burst. With `Q_CLUSTER_SYNC=true` the
scheduler is off, so run `python manage.py purge_q_tasks` by hand.

**Running the queue.** `qcluster` is needed whenever `Q_CLUSTER_SYNC=false`:

```bash
python manage.py qcluster
```

That single command starts the worker pool and the scheduler, so it must run exactly once per
deployment. Gunicorn does **not** start it. `render.yaml` targets the free plan, where no
Background Worker exists, so `start.sh` launches `qcluster` and Gunicorn together in the one Web
Service (`startCommand: bash start.sh`). On a paid plan, set `RUN_QCLUSTER=false`, start only
Gunicorn in the web service, and run `qcluster` as a Background Worker (see
[DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md)). For a single-process local run, `Q_CLUSTER_SYNC=true`
executes tasks inside the request and needs no `qcluster`, but then
`python manage.py dispatch_notifications` must be run manually to sweep overdue retries. Console
mode is what the log shows; switch to Actual in the admin to really send — but note that Render's
free plan blocks outbound SMTP, so real mail there needs an HTTPS email API or a paid instance.

**Admin → *Notifications* is the ledger**: what went out, what is waiting, what gave up and why
(`last_error`). The *Put these back in the queue with a fresh set of attempts* action resets a
failed row to pending with `attempts` at zero; it only makes rows due and lets the next sweep do
the work, so it helps even while the queue is stopped.

SMS is not built yet, but its half of the plumbing is: a `Notification` row with `channel = sms`
needs a sender in `notifications/sending.py:send_notification` and then gets the same attempts,
waits, ledger and recovery as email does.

## Deploying on Render

The repository includes a native-Python `render.yaml` and `.python-version` (3.12). See
[DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) for the full walkthrough, environment variables and
the worker options. In short:

- build: `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate --noinput`
- web start: `bash start.sh` — Gunicorn plus `qcluster` in one service (free plan, no Background Worker)
- worker start (paid async mode): `python manage.py qcluster`, with `RUN_QCLUSTER=false` on the web service

If the Web Service was created by hand, set its **Start Command** to `bash start.sh` and add the
environment variables listed in the guide; `render.yaml` is not applied to existing manual services.

The free plan has no Render Shell and blocks outbound SMTP ports `465`/`587`: create the first
admin at `/accounts/setup/` (only until the first superuser exists; optionally protect it with
`ADMIN_SETUP_TOKEN`), or run `create_super_admin` from your machine against the Neon `DATABASE_URL`.
Keep **Email settings** on Console (or add an HTTPS email-provider backend) until the web service is
upgraded.

WhiteNoise serves the collected static files. Uploaded media (dish and category photos) goes to
**ImageKit** when `IMAGEKIT_PRIVATE_KEY` and `IMAGEKIT_URL_ENDPOINT` are both set — see
`flame_grill/imagekit_storage.py`, a custom Django storage backend built on the `imagekitio`
SDK, so the admin upload, templates and `image.url` are unchanged and files survive Render
redeploys (the local `media/` disk is ephemeral there). Get the two values from the ImageKit
dashboard (*Developer → API keys* and the account's URL endpoint); the private key is a server
secret for `.env` / the Render dashboard only, never client-side code. Setting only one of the
pair fails startup with a clear message; setting neither keeps the local-disk behaviour below,
which is what development and tests use. `IMAGEKIT_FOLDER` optionally namespaces uploads inside
the library (e.g. `flameandgrill` → `/flameandgrill/foods/…`). Photos uploaded before ImageKit
was enabled keep their `foods/…` names and keep being served locally until
`python manage.py migrate_media_to_imagekit` (add `--dry-run` to preview) uploads them and
repoints their rows.

**Switching between ImageKit and regular media is an env-var decision**
(`IMAGEKIT_ENABLED`, restart/redeploy after changing it): unset means ImageKit when both keys
are set; `false` sends new uploads to regular local `media/` while photos already on ImageKit
keep being served from the CDN (the `HybridMediaStorage` fallback — without it they would 404
locally); `true` forces ImageKit and requires both keys. Switching local → ImageKit is always
safe for existing photos (they keep resolving locally until migrated); switching back keeps
old ImageKit photos visible, but remember regular-media uploads are ephemeral on Render.

With ImageKit off, nothing in front of Django holds those files: WhiteNoise only knows the
static folder, so `flame_grill/urls.py` maps `MEDIA_PATH` (`media/`) onto
`django.views.static.serve` with `MEDIA_ROOT` as the document root, in every mode. `MEDIA_URL`
carries the routed prefix when `SITE_PATH_PREFIX` is set, while the URLconf matches the
already-stripped `media/` — which is why the two live in separate settings. That route is kept
even with ImageKit on, for any legacy local files not yet migrated.

## Management commands

`seed_menu` lives in the `foods` app, the account commands live in `users`, and
`dispatch_notifications` lives in `notifications`.

- `dispatch_notifications` — hands every notification whose retry wait has elapsed back to the
  queue; with `Q_CLUSTER_SYNC=true` the sends happen immediately. Useful for local sync runs and
  as a manual recovery when no scheduler is running.
- `purge_q_tasks` — deletes Django-Q's finished-task rows outside the retention windows (the
  periodic cleanup schedule does this automatically while `qcluster` runs). `--success-hours`,
  `--failure-hours` and `--dry-run` override the environment values for one run.
- `seed_menu` — idempotent (uses `update_or_create`) category and dish seeding
- `migrate_media_to_imagekit [--dry-run]` — uploads existing local dish/category photos to
  ImageKit and repoints their rows (requires the `IMAGEKIT_*` env vars; safe to re-run)
- `seed_groups` — creates the `customer` and `customer manager` groups and their permissions;
  `--make-manager EMAIL` (repeatable) puts an existing account in the menu-only manager group
  and sets `is_staff`; `--demo` also creates the throwaway accounts described above
- `create_super_admin` — creates or promotes a staff/superuser with email, full name and
  phone. Flags: `--email --full-name --phone --password [--update]`; prompts
  for anything missing. Enforces the project's password validators.
- `set_admin_password IDENTIFIER` — puts a new password on an existing superuser, found by its
  email address or its mobile number. `python manage.py set_admin_password 01799887766`, or
  `--password` for a non-interactive run; without it the command prompts twice so the value stays
  out of the shell history and the process list. The number is matched the way sign-in matches it,
  so `+880 1799 887766` finds an account saved as `01799887766`. It stops at accounts that are not
  superusers (pointing at `create_super_admin --update`), says so when several share one number and
  changes the lowest id, and after saving warns if `is_staff` or `is_active` would still keep the
  person out of the panel. It also gives a password to an account that had an unusable one.

## Existing databases

The `users` app was extracted after the site already had data, so a database migrated
before it existed needs one manual step **before** any `migrate` or `makemigrations` runs:

```sql
INSERT INTO django_migrations (app, name, applied) VALUES ('users', '0001_initial', now());
```

Without it every management command that touches migrations fails with
`InconsistentMigrationHistory: Migration admin.0001_initial is applied before its dependency
users.0001_initial`. That check compares the applied-migrations table against the dependency
graph and has no bypass switch, and `admin.0001_initial` — which creates `LogEntry`, whose
`user` foreign key points at `AUTH_USER_MODEL` — resolves that swappable dependency to
`users`'s *first* migration. Recording the row is honest bookkeeping, not a hack: no DDL is
outstanding, because `users.0001_initial` only *declares* the model and
`foods.0006_accounts_app` then renames the existing tables onto it.

So the upgrade sequence is: point `AUTH_USER_MODEL` at `users.User`, run the `INSERT` above,
then `python manage.py migrate`. `foods/migrations/0006_accounts_app.py` renames
`foods_user`, `foods_user_groups` and `foods_user_user_permissions` to the `users_*` names
and moves the `foods.user` content type row to `users.user`, so permission rows survive
untouched. Renaming rather than copying keeps primary keys, password hashes, group
memberships, sequences and every referencing foreign key exactly as they were — the `ALTER
TABLE … RENAME` path was chosen over copy-and-retarget for that reason, and `migrate foods
0005` reverses it. A brand-new database skips all of this: `users.0001_initial` creates the
tables, and `foods.0006_accounts_app` no-ops because there is no `foods_user` to rename.

## Notes

- Product photos are uploaded to ImageKit when `IMAGEKIT_*` is configured (see
  `flame_grill/imagekit_storage.py`) and to `MEDIA_ROOT` (`media/`) otherwise, served back
  through the `media/` route in `flame_grill/urls.py`; dish cards fall back to the logo
  artwork in `static/images/logo.svg` when a dish has no image. The admin dish list shows the
  same picture as a 46px `Photo` column (`FoodAdmin.thumb`), sized by the CSS in
  `templates/admin/base_site.html`. On ImageKit, `Food.thumbnail_url` (200px),
  `Food.card_image_url` (800px) and `Food.detail_image_url` (1600px) ask the CDN for resized
  `q-auto,f-auto` copies, so a batch of phone-camera photos stays light; on local disk they
  fall back to the original file. Replacing a photo in the admin leaves the previous file in
  ImageKit (as local disk always did) — clear it from the dashboard if it matters, or use the
  field's *Clear* checkbox, which deletes through the storage backend.
- `staticfiles/` is only needed when `DEBUG=false` with whitenoise manifest storage.
- `users.User` is created in `users/migrations/0001_initial.py`, not a later one, for the
  same `admin.LogEntry` reason as above; `foods/migrations/0001_initial.py` therefore
  depends on it.
- A signed-in customer's own account surface is `/accounts/profile/` and the change-password page
  it links to — there is no separate settings area, and neither page can touch the staff flags on
  an account. A code only ever unlocks the account that asked for it, and the digits are checked
  against the hash of the newest live row for that account.
- Earlier swaps still live in the history: `foods/migrations/0005_custom_user.py` moved the
  accounts out of Django's default `auth_user` + `foods_profile` onto a custom model
  (hashes, names, phones, staff flags and group memberships included) and dropped the
  retired tables; `0006` then moved them again, into their own app.
- Automated tests so far cover the ImageKit storage backend and the media migration command
  (`foods/test_imagekit_storage.py`, SDK client faked — no network or real keys needed).
