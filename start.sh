#!/usr/bin/env bash
# Start the web server.
# Collect static files and run migrations on boot so free-tier deploys (no console)
# always serve the latest admin JS/CSS and pick up schema changes.

set -eu

python manage.py collectstatic --noinput
python manage.py migrate --noinput

bind="0.0.0.0:${PORT:-8000}"
web_concurrency="${WEB_CONCURRENCY:-2}"

exec gunicorn flame_grill.wsgi:application \
    --bind "$bind" \
    --workers "$web_concurrency" \
    --access-logfile -
