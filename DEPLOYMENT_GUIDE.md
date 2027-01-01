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

Render blocks outbound SMTP ports (465/587), so use **Google Gmail API** on the free plan. It sends over HTTPS (port 443) through `notifications.backends.SiteEmailBackend`.

### What credential you need

For this web application (`https://flameandgrillsmokehouse.com.au`), create an **OAuth 2.0 Client ID of type "Web application"**, plus its **Client secret** and a **Refresh token** for the mailbox that sends the emails.

- **Credential type:** *OAuth client ID* → Application type **Web application** (Google's OAuth 2.0 Playground requires a Web application client when you supply your own credentials).
- **Authorized redirect URIs** (needed once, to generate the refresh token in the Playground):
  - `https://developers.google.com/oauth2playground`
  - `https://developers.google.com/oauth2playground/redirectUrl`
  - You do **not** need a redirect URI on `flameandgrillsmokehouse.com.au` for the current setup: the app sends with the stored refresh token and never redirects customers to Google. If you later add an in-admin "Connect Google" button, you would register that callback URL on your domain here.
  - **Authorized JavaScript origins** are not needed (this is server-side only).
- **Required scope:** `https://www.googleapis.com/auth/gmail.send` (send-only; no need for full mailbox access).
- **Not needed:** a service account, domain-wide delegation, or an API key. A service account cannot send as a personal Gmail address without Google Workspace delegation.
- **Sending mailbox:** the Google account you authorize during token generation. Use `orders@flameandgrillsmokehouse.com.au` if your domain is on Google Workspace (also set up SPF/DKIM/DMARC DNS records for the domain so mail reaches inbox), or your personal Gmail otherwise. The **From address** in the admin must be that exact mailbox or a verified "Send mail as" alias of it, or the Gmail API rejects the message.

### Step-by-step setup

1. In [Google Cloud Console](https://console.cloud.google.com/), create or select a project.
2. **APIs & Services → Library → Gmail API → Enable.**
3. **APIs & Services → OAuth consent screen:**
   - App name: `Flame & Grill Smokehouse`; **Application home page:** `https://flameandgrillsmokehouse.com.au`.
   - User type: **External** for a personal Gmail account, or **Internal** if `flameandgrillsmokehouse.com.au` is on Google Workspace.
   - Add the sending mailbox (e.g. `orders@flameandgrillsmokehouse.com.au`) as a **Test user** while the app is in *Testing*.
   - Add the scope `https://www.googleapis.com/auth/gmail.send` (or `.../auth/gmail.compose`, which also includes send).
4. **APIs & Services → Credentials → Create Credentials → OAuth client ID:**
   - Application type: **Web application**, name e.g. `Flame & Grill Smokehouse mail`.
   - Under **Authorized redirect URIs**, add both Playground URLs listed above and save.
   - Copy the **Client ID** and **Client secret**.
5. **Generate the refresh token once** (using [Google OAuth 2.0 Playground](https://developers.google.com/oauthplayground)):
   - Click the gear icon → **OAuth flow:** Server-side, **Access type:** Offline → check **Use your own OAuth credentials** → enter the Client ID and Client secret.
   - In Step 1, select **Gmail API v1 → `https://www.googleapis.com/auth/gmail.send`**, then **Authorize APIs**.
   - Sign in as the **exact mailbox that will send the site's emails** and approve access (for an unverified app: *Advanced → Go to Flame & Grill Smokehouse (unsafe)*).
   - In Step 2, click **Exchange authorization code for tokens** and copy the **Refresh token** (it starts with `1//...`).
   - If the consent screen is *External* and still in **Testing**, refresh tokens expire after 7 days and the sending mailbox must be listed as a **Test user**. Publish the app (or use Workspace **Internal**) for a long-lived token.
6. In **Admin → Email settings**, set:
   - **Mode:** `Google Gmail API (HTTPS - works on Render)`
   - **From address:** `orders@flameandgrillsmokehouse.com.au` (the mailbox authorized in step 5)
   - **Google OAuth client ID**, **Google OAuth client secret**, **Google OAuth refresh token**
   - Alternatively set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REFRESH_TOKEN` as Render environment variables; admin values take precedence over the env fallbacks. The **From address** is always taken from the admin row.
   - Secrets are write-only in the admin: leaving a secret box empty keeps the saved value.

7. Place a test order (or request a password reset) and check the receiving inbox and Render logs.

On a VPS or paid plan that permits SMTP, switch the same admin setting to **SMTP server** and fill in the SMTP host/port/username/password.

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
- Emails are sent directly when the related action happens; there is no notification table or queue.
- If you need scheduled/background processing in the future, add it as a separate design choice; it is intentionally not part of this setup.
