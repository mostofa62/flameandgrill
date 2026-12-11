# Flame & Grill — Render.com Deployment Guide

This project deploys to Render as a **native Python** service (no Docker). PostgreSQL is
provided by Neon (or Render Postgres), and background work uses **Django-Q with its ORM broker**,
so no Redis server is required.

## Architecture

| Piece | What runs it |
| --- | --- |
| Web app | Render **Web Service**: `bash start.sh` → Gunicorn + `flame_grill.wsgi:application` |
| Static files | WhiteNoise, populated by `collectstatic` during the build |
| Database | Neon PostgreSQL, supplied through `DATABASE_URL` |
| Background tasks | **Django-Q** (`django_q` app, ORM broker, tasks stored in PostgreSQL) |
| Queue worker | `start.sh` runs `python manage.py qcluster` inside the Web Service on the free plan; a separate Background Worker on paid plans |
| Scheduled jobs | Django-Q's scheduler inside `qcluster`: the once-a-minute retry sweep and the periodic (hourly by default) task-log cleanup, both created by migration |

There is **no Celery, no Redis server, and no Docker** in this deployment. Django-Q still installs
the `redis` Python client transitively (it is declared by the package), but the project never
connects to a Redis server because `Q_CLUSTER["orm"] = "default"`.

If you already created the Web Service by hand, Render does not apply `render.yaml` to it — skip
the Blueprint steps and follow
[Deploy manually](#deploy-manually-without-the-blueprint).

## Two supported modes

### A. Free tier — one Web Service, qcluster bundled (default)

- `Q_CLUSTER_SYNC=false`; `startCommand` is `bash start.sh`.
- `start.sh` launches `python manage.py qcluster` and Gunicorn side by side in the same Web
  Service. `qcluster` executes queued tasks **and** drives the scheduler, so the once-a-minute
  retry sweep works without a paid Background Worker.
- The web request writes the `Notification` row and enqueues a task; `qcluster` performs the send.
- Render's 512 MB / 0.1 CPU free instance is small: `render.yaml` sets `Q_CLUSTER_WORKERS=1`
  and `WEB_CONCURRENCY=1`, so there is one Gunicorn worker plus one queue worker. Raise
  `WEB_CONCURRENCY` only if the service has memory to spare.
- Free web services sleep after 15 minutes of inactivity. Sleeping also pauses `qcluster`, queued
  tasks and the scheduler; the next request wakes everything and the queue resumes. See
  [KEEP_ALIVE_SOLUTION.md](KEEP_ALIVE_SOLUTION.md) if that pause matters.
- `start.sh` starts `qcluster` exactly once. Do not also run it in a second service while
  `RUN_QCLUSTER` is true on the web service.

If you would rather not bundle `qcluster` at all, set `Q_CLUSTER_SYNC=true` instead: tasks run
inside the request, but there is no scheduler, so retry overdue rows with
`python manage.py dispatch_notifications` and trim Django-Q's task log with
`python manage.py purge_q_tasks` manually or from an external cron.

### B. Paid — Web Service + Background Worker

- `Q_CLUSTER_SYNC=false` everywhere.
- Set `RUN_QCLUSTER=false` on the Web Service so `start.sh` starts only Gunicorn.
- Add a Background Worker with the start command `python manage.py qcluster`.
- The web request only writes the `Notification` row and enqueues a task; the worker performs
  the send and the scheduler runs `dispatch_due_notifications()` every minute.
- This is the recommended setup once the project has paying traffic.

`render.yaml` describes mode A and contains a commented-out worker block for mode B.

## Files that matter

| File | Role |
| --- | --- |
| `requirements.txt` | Django 4.2, Gunicorn, WhiteNoise, `django-q`, `setuptools` (Django-Q 1.3.9 imports `pkg_resources`) |
| `.python-version` | Pins Render to Python `3.12.11` (Django 4.2 does not support 3.14) |
| `render.yaml` | Render Blueprint: build, start, health check, env vars |
| `start.sh` | Starts Gunicorn and, on the free plan, `qcluster` in the same service |
| `.gitattributes` | Forces LF line endings on `*.sh` so `start.sh` runs in Render's Linux build |
| `flame_grill/settings.py` | `DATABASE_URL` handling, `Q_CLUSTER`, logging, security, WhiteNoise |
| `notifications/tasks.py` | Plain Django-Q task functions (`deliver_notification`, `dispatch_due_notifications`) |
| `notifications/outbox.py` | Writes the `Notification` row and calls `async_task(...)` |
| `notifications/maintenance.py` | Deletes finished Django-Q task-log rows by age |
| `notifications/migrations/0003_schedule_notification_sweep.py` | Creates the recurring sweep schedule |
| `notifications/migrations/0004_schedule_task_cleanup.py` | Creates the recurring task-log cleanup schedule |
| `notifications/management/commands/dispatch_notifications.py` | Manual sweep when no scheduler is running |
| `notifications/management/commands/purge_q_tasks.py` | Manual Django-Q task-log cleanup |

## Environment variables

Set these in the Render dashboard (or let `render.yaml` prompt for them).

### Required

| Variable | Value / source |
| --- | --- |
| `DATABASE_URL` | Neon connection string, e.g. `postgresql://user:password@ep-name.region.aws.neon.tech/flameandgrill?sslmode=require` |
| `DJANGO_SECRET_KEY` | Long random value. `render.yaml` uses `generateValue: true`. Required when `DEBUG=false`. |
| `DEBUG` | `false` in production |
| `PYTHON_VERSION` | `3.12.11` |

### Recommended

| Variable | Value |
| --- | --- |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,your-custom-domain.com`; Render's own hostname is added automatically from `RENDER_EXTERNAL_HOSTNAME` |
| `CSRF_TRUSTED_ORIGINS` | `https://your-custom-domain.com`; the Render hostname is added automatically |
| `Q_CLUSTER_SYNC` | `false` in both modes; `qcluster` handles the tasks. Use `true` only for local single-process runs |
| `RUN_QCLUSTER` | `true` on the free plan (default; `start.sh` bundles it); `false` on the web service when a Background Worker runs qcluster |
| `Q_CLUSTER_WORKERS` | `1` on the free plan; `2` or higher on a paid worker |
| `WEB_CONCURRENCY` | Gunicorn workers started by `start.sh`; `1` on the free plan, `2`+ when memory allows |
| `PYTHONUNBUFFERED` | `1` so `qcluster` and Gunicorn logs reach Render without buffering |
| `DB_CONN_MAX_AGE` | `600` (set `0` if Neon closes idle connections aggressively) |
| `Q_TASK_SUCCESS_RETENTION_HOURS` | Hours of successful Django-Q task rows to keep; default `24` |
| `Q_TASK_FAILURE_RETENTION_HOURS` | Hours of failed Django-Q task rows to keep; default `168` (7 days) |
| `Q_TASK_CLEANUP_INTERVAL_HOURS` | Hours between task-log cleanups; default `1`. Read once when migration `0004` seeds the schedule — afterwards change it under Admin → Scheduled tasks (`24` = daily) |
| `DJANGO_LOG_LEVEL` | `INFO` |

### Do not set

| Old variable | Why |
| --- | --- |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `CELERY_TASK_ALWAYS_EAGER` | Celery has been removed |
| `Q_TASK_EAGER`, `Q_TASK_EAGER_PROPAGATES`, `Q_DATABASE_URL` | These were not valid Django-Q settings; use `Q_CLUSTER_SYNC` and `DATABASE_URL` |
| `REDIS_HOST`, `REDIS_PORT`, `REDIS_PASSWORD` | No Redis server is used |

## Free-plan operational limits

- **No Render Shell or one-off jobs.** For the first admin account, open
  `https://<your-service>.onrender.com/accounts/setup/` after the first successful deploy and
  create it there. The page works only when **no superuser exists yet**; once the first superuser
  is created it locks and redirects to sign-in (and the login-page link disappears). To protect the
  brief first-deploy window on a public URL, set `ADMIN_SETUP_TOKEN` in Render and open
  `/accounts/setup/?token=YOUR_VALUE`. As a fallback you can still run
  `python manage.py create_super_admin ...` from your own machine with `DATABASE_URL` pointing at
  Neon.
- **No outbound SMTP.** Render blocks ports `25`, `465` and `587` on free web services, so
  **Admin → Email settings → Actual** (SMTP) times out. Keep it on **Console** while the site runs
  free: each message is written to the Render log and still recorded in *Notifications*. To send
  real mail, either use an HTTPS email API (Resend, SendGrid, Mailgun, …) with a backend added in
  `notifications/backends.py` (not built yet), or move the web service to a paid instance type,
  which unblocks SMTP on ports `465`/`587`.
- **One small instance.** 512 MB RAM, 0.1 CPU, no scaling beyond one instance; the bundled
  `qcluster` competes with Gunicorn for those resources.
- **750 instance hours per workspace per month.** An always-awake service uses roughly 720–744
  hours, so do not run a second Free web service alongside it.
- **Idle spin-down.** After 15 minutes without inbound traffic the service (and its `qcluster`)
  stops; the next request starts it again.

## Deploy with the Blueprint (recommended)

1. Push this repository to GitHub/GitLab/Bitbucket.
2. In Render, choose **New → Blueprint** and select the repository. Render reads `render.yaml`.
3. When prompted, paste the Neon `DATABASE_URL`.
4. Deploy. The web build runs:

   ```bash
   pip install -r requirements.txt
   python manage.py collectstatic --noinput
   python manage.py migrate --noinput
   ```

5. The web start command is:

   ```bash
   bash start.sh
   ```

   which launches:

   ```text
   python manage.py qcluster          # queue worker + scheduler
   gunicorn flame_grill.wsgi:application --bind 0.0.0.0:$PORT --workers 1 --access-logfile -
   ```

## Deploy manually (without the Blueprint)

If you created the Web Service by hand in the Render dashboard, Render does **not** apply
`render.yaml` to it. Enter the same settings on the service itself.

### 1. Service settings

Open the service → **Settings → Build & Deploy** and set:

| Render field | Value |
| --- | --- |
| Service type | **Web Service** |
| Runtime | **Python 3** |
| Branch | the branch containing `start.sh` (for example `render_com_production`) |
| Root Directory | repository root (leave empty) |
| Build Command | `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate --noinput` |
| **Start Command** | **`bash start.sh`** |
| Health Check Path | `/` |
| Instance Type | **Free** |

Keep the Build Command on **one line with `&&`**. Render runs that field as a single shell
command; pasted line breaks become spaces, which makes pip treat `python manage.py ...` as extra
package arguments and fail with `no such option: --noinput`.

`bash start.sh` is the important part. It starts Django-Q's `qcluster` **and** Gunicorn in the
same container. If the Start Command is only the bare Gunicorn command, the queue worker and the
retry scheduler never start and notifications stay `pending`.

### 2. Environment variables

Open **Environment → Environment Variables** and add/update:

| Key | Value |
| --- | --- |
| `DATABASE_URL` | Neon connection string |
| `DJANGO_SECRET_KEY` | long random value |
| `DEBUG` | `false` |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,your-custom-domain.com` (Render's own hostname is added automatically) |
| `CSRF_TRUSTED_ORIGINS` | `https://your-custom-domain.com` (the Render hostname is added automatically) |
| `Q_CLUSTER_SYNC` | `false` |
| `Q_CLUSTER_WORKERS` | `1` |
| `WEB_CONCURRENCY` | `1` |
| `PYTHONUNBUFFERED` | `1` |
| `PYTHON_VERSION` | `3.12.11` (optional; `.python-version` also pins it) |

Do **not** set `RUN_QCLUSTER=false` on the free plan — that turns the bundled worker off.
Remove any old `CELERY_*`, `Q_TASK_EAGER*`, `Q_DATABASE_URL`, `REDIS_*` variables, and make sure
`Q_CLUSTER_SYNC` is `false`, not `true`.

### 3. Deploy

Push the branch that contains `start.sh` and `.gitattributes`, then use **Manual Deploy → Deploy
latest commit** (or let auto-deploy pick it up). The build runs migrations and `collectstatic`;
the start command runs `start.sh`.

### 4. Confirm both processes started

In the service log you should see Gunicorn's `Booting worker` lines **and** Django-Q's `[Q]` lines
(for example `Q Cluster-... running`). If only Gunicorn appears, the Start Command is still the
plain Gunicorn command. If tasks stay `pending`, check `Q_CLUSTER_SYNC=false` and that
`RUN_QCLUSTER` is not `false`.

### Does this fit the Free plan?

Yes. Render's free plan gives you one Web Service, and this setup uses only that one service:

- no Background Worker — `qcluster` runs inside the Web Service
- no Cron Job — Django-Q's scheduler runs inside the same `qcluster`
- no Redis / Key Value — the ORM broker uses PostgreSQL
- no persistent disk — static files come from the build

All three pieces (Gunicorn, `qcluster`, the scheduler) share the free instance's 512 MB RAM and
0.1 CPU. The limits to keep in mind are listed in
[Free-plan operational limits](#free-plan-operational-limits) above: idle spin-down, blocked SMTP,
no Render Shell, and the 750-hour monthly allowance.

Make sure `start.sh` is in the repository root and checked out with LF line endings
(`.gitattributes` handles this).

## Adding the async worker (paid)

The default free-plan setup already runs `qcluster` inside the Web Service. To move it to its
own service:

1. Create a **Background Worker** service from the same repository.
2. Build command: `pip install -r requirements.txt`
3. Start command:

   ```bash
   python manage.py qcluster
   ```

   **Gunicorn does not start this process.** Run `qcluster` exactly once per deployment.
4. Set the worker's `DATABASE_URL`, `DJANGO_SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS` and
   `Q_CLUSTER_SYNC=false`.
5. On the **Web Service**, set `RUN_QCLUSTER=false` (so `start.sh` starts only Gunicorn) and keep
   `Q_CLUSTER_SYNC=false` so the web process only enqueues.
6. Run migrations from one place only (the web build command above is sufficient). If both
   services build at once and you see a migration race, give the worker a start command of
   `python manage.py migrate --noinput && python manage.py qcluster`, or deploy the worker after
   the web service's first successful deploy.

## Migrations

- `python manage.py migrate --noinput` runs in the web build command.
- This creates the Django tables, the Django-Q tables (`django_q_*`), and two recurring
  schedules: **Notification retry sweep** (every minute) and **Django-Q task log cleanup**
  (every `Q_TASK_CLEANUP_INTERVAL_HOURS` hours, default hourly; first run at the next full hour).
- Both schedules are editable in **Admin → Scheduled tasks**. The retry sweep runs every minute;
  the per-row `next_attempt_at` still decides when a failed message is actually due. The cleanup
  is one scheduled task per run (never one task per deleted row) and deletes, in batches of
  1,000, finished Django-Q task rows older than `Q_TASK_SUCCESS_RETENTION_HOURS` and
  `Q_TASK_FAILURE_RETENTION_HOURS` — a rolling window, so each run removes the next slice as
  rows age past the cutoff. `Q_TASK_CLEANUP_INTERVAL_HOURS` is read only when the schedule is
  first seeded by migration `0004`; after that, edit the schedule row itself (e.g. Daily with
  next run at 03:00) if a late-night cleanup is preferred — redeploys will not overwrite it.
  Runs missed while the free service sleeps collapse into a single run on wake.
  `python manage.py purge_q_tasks` does the same cleanup by hand.

## Static files and uploads

- `collectstatic` writes to `staticfiles/`; WhiteNoise serves it in production.
- `STATIC_URL` is `/static/` at the domain root, or `/<SITE_PATH_PREFIX>/static/` behind a
  prefix-stripping proxy.
- Admin uploads (dish/category photos) go to **ImageKit** when `IMAGEKIT_PRIVATE_KEY` and
  `IMAGEKIT_URL_ENDPOINT` are both set in the dashboard (free account:
  imagekit.io → *Developer → API keys*); `flame_grill/imagekit_storage.py` is the Django
  storage backend behind it, and the private key must stay a server-side secret. Set it up
  before relying on uploads in production, because Render's filesystem is **ephemeral** —
  files left in `MEDIA_ROOT` (`media/`, the fallback when the two vars are empty) disappear
  on redeploy. After enabling ImageKit, run `python manage.py migrate_media_to_imagekit`
  once (from a shell against the same database) to upload any photos already on disk;
  `--dry-run` previews it. `IMAGEKIT_FOLDER` optionally namespaces the library folder.
- **Switching back to regular media:** set `IMAGEKIT_ENABLED=false` in the dashboard (keys
  can stay in place) and redeploy/restart. New uploads then go to local `media/` — ephemeral
  on Render, so treat that mode as temporary — while photos already on ImageKit keep being
  served from the CDN. `IMAGEKIT_ENABLED=true` forces ImageKit (both keys required); empty
  means auto from whether the keys are set.

## Logging and health

- All application logs go to stdout/stderr, which Render captures. `DJANGO_LOG_LEVEL` controls
  the level.
- Django-Q writes its own `[Q]` lines to stdout.
- The health check path `/` returns the storefront, so a healthy response means Django, the
  database connection, and the templates are all working.

## Security notes

- `DJANGO_SECRET_KEY` must be set when `DEBUG=false`; settings refuse to start with the dev key.
- `DEBUG=false` enables secure session/CSRF cookies by default.
- `SECURE_SSL_REDIRECT` defaults to `false` because Render's internal health check can fail when
  it is on. Render already serves the public site over HTTPS. Set
  `SECURE_SSL_REDIRECT=true` only if your setup needs the redirect and your health check still
  passes.
- No credentials are committed; `DATABASE_URL` is a dashboard secret (`sync: false` in
  `render.yaml`).

## Verifying the deployment

1. Open the Render URL. The menu should load and static CSS/images should appear.
2. Create the first admin account. On the free plan there is no Render Shell, so use
   `https://<your-service>.onrender.com/accounts/setup/`. If you set `ADMIN_SETUP_TOKEN`, use
   `/accounts/setup/?token=YOUR_VALUE` (the public login link is hidden in that mode). The page
   works only until the first superuser exists, then it locks itself. If you prefer the command
   line, run `python manage.py create_super_admin ...` locally with `DATABASE_URL` pointing at Neon.
3. Place a test order. Check:
   - **Admin → Notifications** shows a row.
   - The Render log contains both Gunicorn request lines and Django-Q `[Q]` lines, and the row
     moves to `sent` (or `failed` with `last_error`).
   - In paid mode, the Background Worker log shows the task instead.
4. Check **Admin → Scheduled tasks** for the **Notification retry sweep** and
   **Django-Q task log cleanup** rows. The scheduler is inside `qcluster`, so they run whenever
   `start.sh` is keeping `qcluster` alive.
5. To test the retry sweep manually, run `python manage.py dispatch_notifications` from your
   machine with `DATABASE_URL` pointing at Neon. On the free plan the bundled scheduler normally
   handles it; there is no Render Shell to run it in.

## Email providers (multi-provider system)

Mail leaves through per-provider rows managed in **Admin → Email providers**
(Mailjet, Mailtrap and Brevo over HTTPS, plus optional SMTP and a development
console transport). On Render Free an HTTPS API provider must be the enabled
path — outbound SMTP is blocked. The full setup (verified sender/domain per
provider, internal quotas, strategies, webhooks, troubleshooting) lives in
`EMAIL_SYSTEM.md`. After deploying migration `0005`, check Email providers
before the next order: existing SMTP setups carry over enabled from the old
Email Settings row, everything else starts disabled (console enabled only
when no complete SMTP setup existed).

## Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| `ModuleNotFoundError: No module named 'pkg_resources'` | `setuptools` is missing; it is in `requirements.txt` for Django-Q 1.3.9 |
| `Set DJANGO_SECRET_KEY before running with DEBUG=false` | Add `DJANGO_SECRET_KEY` to the environment |
| Static files 404 | `collectstatic` did not run, or `DEBUG`/WhiteNoise settings changed |
| Tasks stay `pending` | `qcluster` is not running. Check the web log for `[Q]` lines, confirm `RUN_QCLUSTER` is not `false`, and that `start.sh` is used. In paid mode, check the worker service. Or set `Q_CLUSTER_SYNC=true` as a temporary fallback |
| Worker exits with `relation "django_q_task" does not exist` | Migrations have not run; deploy the web service first or run `migrate` in the worker start command |
| `start.sh: command not found` / `\r` errors | The script was checked out with CRLF endings; keep the `.gitattributes` entry (`*.sh text eol=lf`) and the start command `bash start.sh` |
| qcluster dies with an out-of-memory kill on the free plan | Keep `WEB_CONCURRENCY=1` and `Q_CLUSTER_WORKERS=1`; restart the service. If it persists, the free 512 MB instance is too small for the queue and needs a paid plan |
| `DisallowedHost` | Add the domain to `ALLOWED_HOSTS`; Render's hostname is added automatically |
| CSRF failures on a custom domain | Add the full `https://...` origin to `CSRF_TRUSTED_ORIGINS` |
| Emails print to the log instead of sending | The **console provider** is the only enabled one under **Admin → Email providers** (attempt history shows `console`). Enable a REST API provider (Mailjet/Mailtrap/Brevo) with its credentials, sender and internal quota; Render Free blocks SMTP ports `25`/`465`/`587`. See `EMAIL_SYSTEM.md` |
| SMTP times out | Expected on Free web services (ports `25`/`465`/`587` blocked), and port `25` is blocked on paid plans too. Use an HTTPS API provider on Free, or ports `465`/`587` on a paid instance |
| Email deliveries stuck `pending`/`deferred` | Check **Admin → Email deliveries → Email dashboard**: provider quota (deferred), provider health, and the Django-Q section. Tests/manual sweep: `python manage.py dispatch_notifications` and `python manage.py dispatch_email_deliveries` |
| Free service slow on first request | Render free web services sleep after 15 minutes; see `KEEP_ALIVE_SOLUTION.md` |

## Quick reference

```text
Web build:    pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate --noinput
Free start:   bash start.sh                         # Gunicorn + qcluster in one Web Service
Paid start:   RUN_QCLUSTER=false bash start.sh      # Gunicorn only; qcluster runs in the worker
Worker start: python manage.py qcluster
Manual sweep: python manage.py dispatch_notifications
```

Do not run `qcluster` twice: it must run exactly once per deployment, either from `start.sh`
(free plan) or from the Background Worker (paid plan).
