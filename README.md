# Flame & Grill (Django)

A small food ordering site built with Django 4.2 and PostgreSQL. It covers a public menu, a session cart, guest checkout with no payment step, a PDF invoice, account sign-up and sign-in, email notifications, and Django admin for the menu, orders, and mail settings.

## Features

- Browse dishes by category and search the menu
- Session cart: add, change quantity, remove, clear
- Checkout as a guest or a signed-in customer (name, phone, optional email, delivery address, payment choice, note)
- Order history for signed-in customers
- PDF invoice for an order
- Email confirmation after checkout (configurable from admin)
- Django admin for categories, dishes, orders, site settings, and email settings
- Seed command for sample categories and dishes

## Stack

- Python 3.12+
- Django 4.2 LTS
- PostgreSQL
- `django-environ` for configuration
- `django-solo` for single-row settings
- WhiteNoise for static files
- Gunicorn for production serving
- ReportLab for invoice PDFs
- ImageKit (optional) for media storage

## Local setup

1. Create a virtual environment and install dependencies:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. Copy `.env.example` to `.env` and fill in your values. At minimum set a real `DJANGO_SECRET_KEY` and a working `DATABASE_URL` (or the `POSTGRES_*` values).

3. Run migrations and start the server:

   ```powershell
   python manage.py migrate
   python manage.py createsuperuser
   python manage.py seed_menu
   python manage.py runserver
   ```

4. Open the site:

   - Storefront: `http://127.0.0.1:8000/`
   - Admin: `http://127.0.0.1:8000/admin/`

## Environment variables

See `.env.example` for the full list. The important ones are:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string (preferred) |
| `DJANGO_SECRET_KEY` | Required when `DEBUG=false` |
| `DEBUG` | `true` for local development |
| `ALLOWED_HOSTS` | Comma-separated hostnames |
| `CSRF_TRUSTED_ORIGINS` | Comma-separated trusted origins |
| `IMAGEKIT_PRIVATE_KEY` / `IMAGEKIT_URL_ENDPOINT` | Optional media storage on ImageKit |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` / `GOOGLE_REFRESH_TOKEN` | Optional Gmail API OAuth credentials (fallback for admin fields) |

## Email

Outgoing mail is configured from the Django admin (**Email settings**). Choose one transport:

- **Console** - writes messages to the server log (development)
- **Google Gmail API** - sends over HTTPS (port 443), so it works on Render where SMTP ports are blocked
- **SMTP server** - regular SMTP, works on a VPS / paid plan

This deployment sends from the free personal Gmail **`grilledempire111@gmail.com`** (Google Workspace is paid and not required). Customers see that address in the `From` header; `flameandgrillsmokehouse.com.au` is only the website domain.

To use the Gmail API you need an **OAuth 2.0 Client ID (Web application)**, its **Client secret**, and a **Refresh token** authorized for `grilledempire111@gmail.com` with the `gmail.send` scope (no service account or API key):

1. Sign in as `grilledempire111@gmail.com` and use Google's [Personal mode onboarding](https://console.cloud.google.com/auth/overview/personal) to create the project and a **Web application** OAuth client (register the OAuth Playground redirect URIs from the guide). Personal mode requires no verification and no 7-day refresh-token expiry.
2. Enable the **Gmail API** and allow the `https://www.googleapis.com/auth/gmail.send` scope if prompted.
3. Generate a refresh token once in the [OAuth 2.0 Playground](https://developers.google.com/oauthplayground) using your own client ID/secret, signing in as `grilledempire111@gmail.com`.
4. Enter the client ID, client secret, refresh token, and `grilledempire111@gmail.com` as **From address** in **Admin -> Email settings**, set mode to **Google Gmail API**, and save.

See `DEPLOYMENT_GUIDE.md` → **Email on Render (Gmail API)** for exact redirect URIs, step-by-step instructions, fixing `redirect_uri_mismatch` (or generating the token locally via `scripts/get_gmail_refresh_token.py`), and how to switch to a domain/Workspace sender or SMTP later.

Emails are sent directly when the related action happens: order confirmations (including sign-in email and claim/registration details), password reset links, and change-password OTP codes. There is no queue, scheduler, or notification table.

## Commands

```powershell
python manage.py seed_menu
python manage.py create_super_admin
python manage.py set_admin_password
```

## Deployment

Render deployment notes are in `DEPLOYMENT_GUIDE.md`. The default Render start command is:

```bash
bash start.sh
```

`start.sh` starts Gunicorn.
