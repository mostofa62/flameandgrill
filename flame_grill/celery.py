import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "flame_grill.settings")

app = Celery("flame_grill")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
