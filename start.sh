#!/usr/bin/env bash
# Start the web server.
# Run migrations on boot so free-tier deploys (no shell access) pick up schema changes.

set -eu

python manage.py migrate --noinput

bind="0.0.0.0:${PORT:-8000}"
web_concurrency="${WEB_CONCURRENCY:-2}"

exec gunicorn flame_grill.wsgi:application \
    --bind "$bind" \
    --workers "$web_concurrency" \
    --access-logfile -
