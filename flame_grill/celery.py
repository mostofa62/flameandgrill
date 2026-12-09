import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "flame_grill.settings")

app = Celery("flame_grill")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

# Django-Q integration: tell Django-Q to use this Celery app for task discovery.
# With Q_TASK_EAGER=True tasks will run synchronously in the web process.
# This allows the existing @shared_task decorated tasks to work without modification.
try:
    from q import api  # noqa: F401 (registers Django-Q integration)
except ImportError:
    pass
