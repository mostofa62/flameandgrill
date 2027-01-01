#!/usr/bin/env bash
# Start the web server.

set -eu

exec gunicorn flame_grill.wsgi:application \
  --bind "0.0.0.0:${PORT:-8000}" \
  --workers "${WEB_CONCURRENCY:-2}" \
  --access-logfile -
