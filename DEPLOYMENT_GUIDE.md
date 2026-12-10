# Flame & Grill — Render.com Deployment Guide

This project deploys to Render as a **native Python** service (no Docker). PostgreSQL is
provided by Neon (or Render Postgres), and background work uses **Django-Q with its ORM broker**,
so no Redis server is required.

## Architecture

| Piece | What runs it |
| --- | --- |
| Web app | Render **Web Service**: Gunicorn + `flame_grill.wsgi:application` |
| Static files | WhiteNoise, populated by `collectstatic` during the build |
| Database | Neon PostgreSQL, supplied through `DATABASE_URL` |
| Background tasks | **Django-Q** (`django_q` app, ORM broker, tasks stored in PostgreSQL) |
| Queue worker | `python manage.py qcluster` on a Render **Background Worker** (paid plans) |
| Scheduled retry sweep | Django-Q's scheduler inside `qcluster`; schedule created by migration |

There is **no Celery, no Redis server, and no Docker** in this deployment. Django-Q still installs
the `redis` Python client transitively (it is declared by the package), but the project never
connects to a Redis server because `Q_CLUSTER["orm"] = "default"`.

## Two supported modes

### A. Free tier — one Web Service, synchronous tasks

- `Q_CLUSTER_SYNC=true` (the default in `.env.example` and `render.yaml`).
- Tasks run inside the web process; no worker service is needed.
- Trade-off: a slow SMTP send delays that request.
- The recurring sweep only runs when a worker exists. Run
  `python manage.py dispatch_notifications` manually or from a cron job to retry overdue rows.
- Render free web services sleep after 15 minutes of inactivity; the next request wakes them.
  See [KEEP_ALIVE_SOLUTION.md](KEEP_ALIVE_SOLUTION.md) if that cold start matters.

### B. Paid — Web Service + Background Worker, asynchronous tasks

- `Q_CLUSTER_SYNC=false`.
- Add a Background Worker with the start command `python manage.py qcluster`.
- The web request only writes the `Notification` row and enqueues a task; the worker performs
  the send and the scheduler runs `dispatch_due_notifications()` every minute.
- This is the recommended production setup.

`render.yaml` describes mode A and contains a commented-out worker block for mode B.

## Files that matter

| File | Role |
| --- | --- |
| `requirements.txt` | Django 4.2, Gunicorn, WhiteNoise, `django-q`, `setuptools` (Django-Q 1.3.9 imports `pkg_resources`) |
| `.python-version` | Pins Render to Python `3.12.11` (Django 4.2 does not support 3.14) |
| `render.yaml` | Render Blueprint: build, start, health check, env vars |
| `flame_grill/settings.py` | `DATABASE_URL` handling, `Q_CLUSTER`, logging, security, WhiteNoise |
| `notifications/tasks.py` | Plain Django-Q task functions (`deliver_notification`, `dispatch_due_notifications`) |
| `notifications/outbox.py` | Writes the `Notification` row and calls `async_task(...)` |
| `notifications/migrations/0003_schedule_notification_sweep.py` | Creates the recurring sweep schedule |
| `notifications/management/commands/dispatch_notifications.py` | Manual sweep for single-service mode |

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
| `Q_CLUSTER_SYNC` | `true` for free tier, `false` when a worker runs |
| `Q_CLUSTER_WORKERS` | `2` (or higher on a larger worker plan) |
| `DB_CONN_MAX_AGE` | `600` (set `0` if Neon closes idle connections aggressively) |
| `DJANGO_LOG_LEVEL` | `INFO` |

### Do not set

| Old variable | Why |
| --- | --- |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `CELERY_TASK_ALWAYS_EAGER` | Celery has been removed |
| `Q_TASK_EAGER`, `Q_TASK_EAGER_PROPAGATES`, `Q_DATABASE_URL` | These were not valid Django-Q settings; use `Q_CLUSTER_SYNC` and `DATABASE_URL` |
| `REDIS_HOST`, `REDIS_PORT`, `REDIS_PASSWORD` | No Redis server is used |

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
   gunicorn flame_grill.wsgi:application --bind 0.0.0.0:$PORT --workers 3 --access-logfile -
   ```

## Deploy manually (without the Blueprint)

Create a **Web Service** with:

- Runtime: **Python 3**
- Build command:

  ```bash
  pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate --noinput
  ```

- Start command:

  ```bash
  gunicorn flame_grill.wsgi:application --bind 0.0.0.0:$PORT --workers 3 --access-logfile -
  ```

- Health check path: `/`
- Environment variables: the list above.

## Adding the async worker (paid)

1. Create a **Background Worker** service from the same repository.
2. Build command: `pip install -r requirements.txt`
3. Start command:

   ```bash
   python manage.py qcluster
   ```

   **Gunicorn does not start this process.** Without it, queued tasks wait until a worker runs
   (or until `Q_CLUSTER_SYNC=true`).
4. Set the worker's `DATABASE_URL`, `DJANGO_SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS` and
   `Q_CLUSTER_SYNC=false`.
5. On the web service, also set `Q_CLUSTER_SYNC=false` so the web process only enqueues.
6. Run migrations from one place only (the web build command above is sufficient). If both
   services build at once and you see a migration race, give the worker a start command of
   `python manage.py migrate --noinput && python manage.py qcluster`, or deploy the worker after
   the web service's first successful deploy.

## Migrations

- `python manage.py migrate --noinput` runs in the web build command.
- This creates the Django tables, the Django-Q tables (`django_q_*`), and the recurring sweep
  schedule named **Notification retry sweep**.
- The schedule is editable in **Admin → Scheduled tasks**. It runs every minute; the per-row
  `next_attempt_at` still decides when a failed message is actually due.

## Static files and uploads

- `collectstatic` writes to `staticfiles/`; WhiteNoise serves it in production.
- `STATIC_URL` is `/static/` at the domain root, or `/<SITE_PATH_PREFIX>/static/` behind a
  prefix-stripping proxy.
- Admin uploads go to `MEDIA_ROOT` (`media/`). Render's filesystem is **ephemeral**, so files
  disappear on redeploy. Use S3/Cloudinary or another object store before relying on uploads in
  production.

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
2. Sign in to `/admin/` with a superuser created by
   `python manage.py create_super_admin ...` (run it from the Render shell).
3. Place a test order. Check:
   - **Admin → Notifications** shows a row.
   - With `Q_CLUSTER_SYNC=true`, the row moves to `sent` (or `failed` with `last_error`)
     immediately.
   - With a worker running, the `qcluster` log shows the task and the row changes state.
4. Check **Admin → Scheduled tasks** for the **Notification retry sweep** row.
5. Run `python manage.py dispatch_notifications` from the Render shell to test the retry sweep
   manually.

## Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| `ModuleNotFoundError: No module named 'pkg_resources'` | `setuptools` is missing; it is in `requirements.txt` for Django-Q 1.3.9 |
| `Set DJANGO_SECRET_KEY before running with DEBUG=false` | Add `DJANGO_SECRET_KEY` to the environment |
| Static files 404 | `collectstatic` did not run, or `DEBUG`/WhiteNoise settings changed |
| Tasks stay `pending` | No worker is running. Set `Q_CLUSTER_SYNC=true` or start `python manage.py qcluster` |
| Worker exits with `relation "django_q_task" does not exist` | Migrations have not run; deploy the web service first or run `migrate` in the worker start command |
| `DisallowedHost` | Add the domain to `ALLOWED_HOSTS`; Render's hostname is added automatically |
| CSRF failures on a custom domain | Add the full `https://...` origin to `CSRF_TRUSTED_ORIGINS` |
| Emails print to the log instead of sending | **Admin → Email settings** is in Console mode; switch to Actual and fill the SMTP fields |
| Free service slow on first request | Render free web services sleep after 15 minutes; see `KEEP_ALIVE_SOLUTION.md` |

## Quick reference

```text
Web build:    pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate --noinput
Web start:    gunicorn flame_grill.wsgi:application --bind 0.0.0.0:$PORT --workers 3 --access-logfile -
Worker start: python manage.py qcluster
Manual sweep: python manage.py dispatch_notifications
```
