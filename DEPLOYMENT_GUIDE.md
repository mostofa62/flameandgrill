# Deploying Flame & Grill on Render

This project is a plain Django 4.2 app. The production stack is Gunicorn, WhiteNoise, PostgreSQL (Neon or Render Postgres), and optional ImageKit for media storage.

There is no background worker, scheduler, or queue service in this deployment.

## What Render runs

- **Web service**: `bash start.sh` (starts Gunicorn)
- **Database**: external PostgreSQL via `DATABASE_URL`
- **Static files**: collected during build and served by WhiteNoise
- **Media**: local disk unless ImageKit is configured

## Render Blueprint

`render.yaml` defines a single web service:

- Build command:
  - `pip install -r requirements.txt`
  - `python manage.py collectstatic --noinput`
  - `python manage.py migrate --noinput`
- Start command: `bash start.sh`

If you create the service manually in the Render dashboard, use the same build/start commands.

## Required environment variables

Set these in the Render dashboard (or let the Blueprint define them):

| Variable | Notes |
|---|---|
| `DATABASE_URL` | Neon/Render PostgreSQL connection string |
| `DJANGO_SECRET_KEY` | Required in production (`DEBUG=false`) |
| `DEBUG` | `false` in production |
| `ALLOWED_HOSTS` | Include your Render hostname if needed |
| `CSRF_TRUSTED_ORIGINS` | Include your full `https://...` origin if needed |

Optional:

| Variable | Notes |
|---|---|
| `IMAGEKIT_PRIVATE_KEY` | ImageKit private key (server-side only) |
| `IMAGEKIT_URL_ENDPOINT` | ImageKit URL endpoint |
| `IMAGEKIT_ENABLED` | `true`/`false`; empty means auto-detect from keys |
| `IMAGEKIT_FOLDER` | Optional folder prefix inside ImageKit |
| `WEB_CONCURRENCY` | Gunicorn workers (default `2`, use `1` on small instances) |
| `PYTHONUNBUFFERED` | `1` for prompt logs |
| `ADMIN_SETUP_TOKEN` | Optional token for one-time `/accounts/setup/` |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` / `GOOGLE_REFRESH_TOKEN` | Optional env fallback for Gmail API OAuth credentials (can also be set in Admin -> Email settings) |

## Email on Render (Gmail API)

Render blocks outbound SMTP ports (465/587), so use **Google Gmail API** in production on the free plan. It sends over HTTPS (port 443) through `notifications.backends.SiteEmailBackend`.

1. In Google Cloud Console, enable the **Gmail API** and configure the OAuth consent screen.
2. Create OAuth 2.0 client credentials and generate a refresh token with the `https://www.googleapis.com/auth/gmail.send` scope for the sending mailbox.
3. In **Admin -> Email settings**, set mode to **Google Gmail API**, enter the sender (`from`) address, and fill in the Google client ID, client secret, and refresh token (or set the `GOOGLE_*` variables in Render). Secrets are write-only in the admin.
4. On a VPS or paid plan that permits SMTP, switch the same admin setting to **SMTP server** and fill in the SMTP host/port/username/password.

Emails are sent directly with the request; no queue or scheduler is involved.

## Deploy steps

1. Push the code to GitHub.
2. Create a Neon database (or Render Postgres) and copy the connection string.
3. In Render, create a Blueprint or Web Service from the repo.
4. Set `DATABASE_URL` (and ImageKit vars if using ImageKit).
5. Deploy.

The build runs migrations automatically. After deploy:

- Open `/admin/` and sign in.
- If no superuser exists yet, use the one-time setup route if enabled/configured for your workflow.
- Configure **Email settings** in admin for real delivery (Google Gmail API on Render, SMTP on a VPS).

## Notes

- On Render free instances, the filesystem is ephemeral. Uploaded media stored locally will be lost on redeploy/restart; use ImageKit for persistent media.
- Notifications/emails are recorded in the database and sent by the app when the related action happens.
- If you need scheduled/background processing in the future, add it as a separate design choice; it is intentionally not part of this setup.
