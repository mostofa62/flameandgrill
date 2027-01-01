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

Render blocks outbound SMTP ports (465/587), so this site sends through **Google Gmail API** over HTTPS (port 443) via `notifications.backends.SiteEmailBackend`.

### Sending from regular Gmail (no Workspace needed)

- **Google Workspace is paid** (a per-user subscription). You do **not** need it — this setup uses your free personal Gmail **`grilledempire111@gmail.com`**.
- Your website is `https://flameandgrillsmokehouse.com.au`, but emails (order confirmations with account/sign-in details, password resets, OTP codes) arrive **From: `grilledempire111@gmail.com`**. The `From address` must be the exact Gmail account you authorize (or a verified "Send mail as" alias of it); the Gmail API rejects other senders.
- Personal Gmail's free sending limit is roughly 500 messages/day, which is plenty for this site.
- **Google Cloud / Gmail API itself is free** at this volume (no card required for the free tier).

### What credential you need

**An OAuth 2.0 Client ID (Web application) + its Client secret + a Refresh token**, created in **Personal mode** for `grilledempire111@gmail.com`:

- **User type: Personal** — use Google's [Personal mode onboarding page](https://console.cloud.google.com/auth/overview/personal) while signed in as `grilledempire111@gmail.com`. Only the account that creates the project can authorize it, which is exactly your one sending mailbox. Personal mode needs **no OAuth app verification, no "unverified app" warning, and no 7-day refresh-token expiry** (unlike the older External/Testing setup).
- **Application type: Web application** (your app is a web app, and Google's OAuth 2.0 Playground requires a Web application client when you supply your own credentials).
- **Authorized redirect URIs** (needed once, to generate the refresh token in the Playground):
  - `https://developers.google.com/oauth2playground`
  - `https://developers.google.com/oauth2playground/redirectUrl`
  - No redirect URI on `flameandgrillsmokehouse.com.au` is needed: the app never redirects customers to Google, it sends using the stored refresh token. **Authorized JavaScript origins** are not needed either (server-side only).
- **Required scope:** `https://www.googleapis.com/auth/gmail.send` (send-only; no need to read mail).
- **Not needed:** Google Workspace, domain email, service account, domain-wide delegation, or API key. A service account cannot send as a personal Gmail address without Workspace delegation.
- **Personal mode is a one-time choice:** the project cannot be converted to External/Internal, and no other Google Account can authorize it. If you later send from a different mailbox (e.g. `orders@flameandgrillsmokehouse.com.au` on Workspace), create a separate Google Cloud project.

### Step-by-step setup

1. Sign in to [Google Cloud Console](https://console.cloud.google.com/) as **`grilledempire111@gmail.com`** (use an incognito/private browser window if other Google accounts are signed in — Personal mode binds to whichever account creates the project).
2. Open the [Personal mode onboarding page](https://console.cloud.google.com/auth/overview/personal):
   - Select or create a Personal mode project.
   - **Application type:** **Web application**, and add both Playground redirect URIs listed above.
   - Accept the Terms of Service → **Continue**.
   - In the *OAuth client created* dialog, copy the **Client ID** and **Client secret** (or download the JSON); the secret is not shown again.
3. **APIs & Services → Library → Gmail API → Enable** (if onboarding did not enable it automatically).
4. If Google asks for scopes (**Google Auth Platform → Data Access** or the OAuth consent screen), add `https://www.googleapis.com/auth/gmail.send`.
5. **Generate the refresh token once** in [Google OAuth 2.0 Playground](https://developers.google.com/oauthplayground):
   - Click the gear icon → **OAuth flow:** Server-side, **Access type:** Offline → check **Use your own OAuth credentials** → paste the Client ID and Client secret.
   - In Step 1, select **Gmail API v1 → `https://www.googleapis.com/auth/gmail.send`**, then **Authorize APIs**.
   - Sign in as `grilledempire111@gmail.com` and approve access. (A `client_user_mismatch` error means you signed in with a different Google Account than the one that created the Personal mode project.)
   - In Step 2, click **Exchange authorization code for tokens** and copy the **Refresh token** (it starts with `1//...`).
6. In **Admin → Email settings**, set:
   - **Mode:** `Google Gmail API (HTTPS - works on Render)`
   - **From address:** `grilledempire111@gmail.com` (plain email address, no display name)
   - **Google OAuth client ID**, **Google OAuth client secret**, **Google OAuth refresh token**
   - Alternatively set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REFRESH_TOKEN` as Render environment variables; admin values take precedence over the env fallbacks. The **From address** is always taken from the admin row.
   - Secrets are write-only in the admin: leaving a secret box empty keeps the saved value.

7. Place a test order (or request a password reset / OTP code) and check the receiving inbox and Render logs. If mail does not arrive, the Render logs show the exact Google OAuth / Gmail API error.

### Troubleshooting `Error 400: redirect_uri_mismatch`

Google rejects the authorization when the `redirect_uri` sent by OAuth 2.0 Playground doesn't **exactly** match one of the client's registered *Authorized redirect URIs*.

1. On the Google error page (or in the browser address bar), find `redirect_uri=...` and copy that exact URL — including scheme, path, and trailing slash.
2. In Google Cloud Console → **Google Auth Platform → Clients** (or **APIs & Services → Credentials**), open the **Web application** client you are using and add that exact URL under **Authorized redirect URIs** → **Save**. Typically both of these are needed:
   - `https://developers.google.com/oauth2playground`
   - `https://developers.google.com/oauth2playground/redirectUrl`
   - (Some older Playground links use `https://developers.google.com/oauthplayground/redirectUrl` — if the error page shows that, add it verbatim.)
3. Wait a few minutes for Google to propagate the change, then retry authorization.
   - **Where each URL goes:** *Authorized redirect URIs* accepts full URLs with a path (the two Playground URLs above). *Authorized JavaScript origins* accepts only an origin with **no path and no trailing slash** (e.g. `https://developers.google.com`) — putting `https://developers.google.com/oauth2playground` there triggers `"/ is not allowed"`. **Leave Authorized JavaScript origins empty**: this app is server-side and never calls Google from browser JavaScript.
4. Also check:
   - The Client ID and Client secret pasted into the Playground gear panel are from **that same client and project**.
   - The client's application type is **Web application**, not Desktop app (Desktop app clients cannot register `developers.google.com` redirect URIs).
   - You are signed in as `grilledempire111@gmail.com`, the account that created the Personal mode project.

**Alternative that avoids redirect URIs completely:** create a **Desktop app** OAuth client in Personal mode (Google allows `http://localhost` callback URIs for Desktop app clients without registering them) and generate the refresh token locally:

```powershell
.\.venv\Scripts\python.exe scripts\get_gmail_refresh_token.py --client-id "YOUR_CLIENT_ID" --client-secret "YOUR_CLIENT_SECRET"
```

The script opens your browser for consent, catches the callback on `http://localhost:8080/`, and prints `GOOGLE_REFRESH_TOKEN` to paste into **Admin → Email settings** (or Render env). Only Client ID, Client secret, and refresh token are needed by the site; it never uses the redirect URI after that one-time step.

### Later, if you move to your own domain email

Google Workspace is a paid subscription. Once you have `orders@flameandgrillsmokehouse.com.au`, create a **separate** Google Cloud project (Personal mode cannot be converted) and repeat the steps authorizing that mailbox, plus add SPF/DKIM/DMARC DNS records for the domain. On a VPS or paid plan that permits SMTP, you can instead switch **Admin → Email settings → Mode** to **SMTP server**.

Emails are sent directly with the request; no queue, scheduler, or notification table is involved.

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
