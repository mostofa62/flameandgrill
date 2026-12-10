"""Register the recurring notification retry sweep with Django-Q's scheduler.

The schedule lives in the database (``django_q.Schedule``), so creating it here means a fresh
deploy gets the sweep automatically after ``migrate``. It is editable afterwards in the admin
under *Scheduled tasks*.
"""

from django.db import migrations
from django.utils import timezone

SCHEDULE_NAME = "Notification retry sweep"
SWEEP_FUNCTION = "notifications.tasks.dispatch_due_notifications"


def create_schedule(apps, schema_editor):
    Schedule = apps.get_model("django_q", "Schedule")
    Schedule.objects.update_or_create(
        name=SCHEDULE_NAME,
        defaults={
            "func": SWEEP_FUNCTION,
            "schedule_type": "I",  # django_q.models.Schedule.MINUTES
            "minutes": 1,
            "repeats": -1,
            "next_run": timezone.now(),
            "cluster": None,
        },
    )


def remove_schedule(apps, schema_editor):
    Schedule = apps.get_model("django_q", "Schedule")
    Schedule.objects.filter(name=SCHEDULE_NAME).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0002_notification"),
        ("django_q", "0014_schedule_cluster"),
    ]

    operations = [
        migrations.RunPython(create_schedule, remove_schedule),
    ]
