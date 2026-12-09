# Flame and Grill - Render.com Free Tier Deployment Guide

## Overview
This guide explains how to deploy the Flame and Grill Django application on Render.com's free tier, using only a Web Service (no separate Celery worker or Beat process required).

### Core Strategy: Django-Q with Eager Mode
- **Django-Q** uses Neon PostgreSQL as the task queue broker (eliminates need for Redis)
- **Q_TASK_EAGER = True** runs all tasks synchronously in the web process
- No separate worker or beat processes needed - Render free tier compatible

## Changes Made

### 1. requirements.txt
Added `django-q>=2.5` - Django-Q task queue using PostgreSQL as broker.

### 2. flame_grill/settings.py
- Added `'q'` to `INSTALLED_APPS`
- Configured `Q_DATABASE_URL` pointing to Neon PostgreSQL
- Set `Q_TASK_EAGER = True` (tasks run in web request thread)
- Set `Q_TASK_EAGER_PROPAGATES = True`
- Removed `CELERY_BEAT_SCHEDULE` (no separate beat process needed)
- Kept Celery config with `CELERY_TASK_ALWAYS_EAGER = True` for compatibility
- Set `Q_SCHEDULER_DATABASE_TABLE = True`

### 3. .env.example
- Added `POSTGRES_URL`: Neon connection string format
- `Q_DATABASE_URL=${POSTGRES_URL}` (auto-substituted by django-environ)
- `Q_TASK_EAGER=True`, `Q_TASK_EAGER_PROPAGATES=True`
- Removed Redis-specific variables (Upstash no longer required)

### 4. flame_grill/celery.py
- Added Django-Q API import for task discovery
- Existing `@shared_task` decorators work with Django-Q

## Render.com Free Tier Deployment

### Step 1: Create Web Service
- Connect GitHub repository to Render
- Service: Web Service
- Build Command: `pip install -r requirements.txt`
- Start Command: `gunicorn flame_grill.wsgi:application --bind 0.0.0.0:$PORT --workers 3`

### Step 2: Add Environment Variables
Go to Render Dashboard → Your Service → Environment:

**Required Variables:**
| Variable | Value |
|---|---|
| `POSTGRES_URL` | `postgres://ep-user:PASSWORD@pg-XXXXX.neon.tech/flameandgrill?sslmode=require` |
| `DJANGO_SECRET_KEY` | Generate random secret key |
| `DEBUG` | `true` (dev) or `false` (prod) |
| `ALLOWED_HOSTS` | `your-service-name.onrender.com,localhost,127.0.0.1` |
| `CSRF_TRUSTED_ORIGINS` | `https://your-service-name.onrender.com` |

**Recommended Variables:**
| Variable | Value |
|---|---|
| `Q_TASK_EAGER` | `true` |
| `Q_TASK_EAGER_PROPAGATES` | `true` |

**Optional (if needed later):**
| Variable | Purpose |
|---|---|
| `CELERY_BROKER_URL` | Upstash Redis URL (for async mode) |
| `CELERY_RESULT_BACKEND` | Upstash Redis URL (for async mode) |

### Step 3: Deploy
- Render automatically runs `python manage.py migrate` on deployment
- Django-Q task tables created in Neon PostgreSQL
- Gunicorn starts the Django app with Django-Q eager mode enabled
- All notification tasks run synchronously

### Step 4: Verify
- Visit your Render URL
- Place an order - notification emails send immediately (synchronous)
- Check Django admin → Notifications - rows appear and are sent immediately
- No background workers needed!

## How It Works

### Task Flow (Eager Mode)
1. **Order placed** → `record_order_confirmation()` records Notification row
2. `hand_over()` → `deliver_notification.delay(pk)` → **runs synchronously immediately**
3. Email sent directly via `send_email()` - no Redis, no worker needed
4. `dispatch_due_notifications` also runs immediately if called

### Database Usage
- **Neon PostgreSQL**: Both Django data + Django-Q task queue
- **No Redis needed**: Upstash free tier not required
- Task state persisted in `q_task` and `q_scheduler` tables in Neon DB

## Task Compatibility

### Existing `@shared_task` decorated functions (no modification needed):
- `notifications.deliver_notification(pk)` - sends one notification
- `notifications.dispatch_due_notifications()` - beat sweep for due notifications

### With `Q_TASK_EAGER = True`:
- Tasks execute in the web request thread
- No blocking for long periods (keep email sending fast)
- Task results available immediately
- Retry logic still works via Notification model `attempts` field

## migrating from Celery to Django-Q

### If you need async mode later:
1. Set `Q_TASK_EAGER = False`
2. Install Upstash Redis (or any Redis)
3. Set `CELERY_BROKER_URL` and `CELERY_RESULT_BACKEND` env vars
4. Deploy a separate Celery Worker on Render (hobbyist plan or more)
5. Deploy a separate Celery Beat process (or use Django-Q scheduler)

### Downgrade path (async → eager):
1. Set `Q_TASK_EAGER = True`
2. Remove/disable Celery worker/beat processes
3. Tasks become synchronous again

## Neon PostgreSQL Connection String Format

Obtain from Neon Console → Connect →:
```
postgres://ep-name:PASSWORD@pg-your-project-name.neon.tech/db-name?sslmode=render
```

Set this as the `POSTGRES_URL` environment variable on Render, and `Q_DATABASE_URL` will auto-configure from it.

## Requirements (requirements.txt)
```
Django>=4.2,<5.0
django-environ>=0.11
django-solo>=2.3
gunicorn>=22.0
psycopg2-binary>=2.9
Pillow>=10.0
whitenoise>=6.6
celery[redis]>=5.4,<6  # kept for compatibility
reportlab>=4.0
django-q>=2.5          # ADDED
```

## Render Free Tier Limitations Solved
✓ Only Web Service required (no worker/beat containers)
✓ No Redis required (Django-Q uses PostgreSQL)
✓ Neon PostgreSQL free tier sufficient for both data + tasks
✓ All notification functionality works synchronously
✓ Easy to switch to async mode later if needed