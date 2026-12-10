#!/usr/bin/env bash
# Start the web server and, in the same container, the Django-Q worker/scheduler.
#
# Render's free plan has no Background Worker service. Running `qcluster` next to Gunicorn
# is how the free plan gets asynchronous task processing and the scheduled retry sweep.
#
# On a paid plan, move qcluster to its own Background Worker service and set
# RUN_QCLUSTER=false (or use the plain Gunicorn start command).
#
# Gunicorn does not start qcluster on its own; it must be launched here.

set -u

bind="0.0.0.0:${PORT:-8000}"
web_concurrency="${WEB_CONCURRENCY:-2}"

qcluster_pid=""
if [ "${RUN_QCLUSTER:-true}" != "false" ]; then
    python manage.py qcluster &
    qcluster_pid=$!
fi

gunicorn flame_grill.wsgi:application \
    --bind "$bind" \
    --workers "$web_concurrency" \
    --access-logfile - &
gunicorn_pid=$!

shutdown() {
    kill -TERM "$gunicorn_pid" 2>/dev/null || true
    if [ -n "$qcluster_pid" ]; then
        kill -TERM "$qcluster_pid" 2>/dev/null || true
    fi
}
trap shutdown TERM INT

# If either process exits, stop the other and let Render restart the service.
status=0
wait -n || status=$?
shutdown
wait || true
exit "$status"
