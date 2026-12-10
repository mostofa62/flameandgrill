"""Register the recurring cleanup of Django-Q's own task log.

Django-Q keeps a row for every finished task, and only trims *successful* rows by count
(``save_limit``); failed rows are never removed. This schedule deletes both by age, using the
retention windows from the environment. It is a single scheduled task each run — the purge
itself is a couple of batched DELETEs inside that one task, never a task per row.

How often it runs comes from ``Q_TASK_CLEANUP_INTERVAL_HOURS`` (default 1, i.e. hourly; use 24
for once a day, e.g. late at night). That value is read here, once, when the schedule row is
seeded. The row lives in the database, so afterwards it can be edited under *Admin → Scheduled
tasks* — schedule type (Hourly / Daily / …), interval and next run — without a deploy, and
those edits are not overwritten when ``migrate`` runs again on later deploys.
"""

from datetime import timedelta

from django.conf import settings
from django.db import migrations
from django.utils import timezone

SCHEDULE_NAME = "Django-Q task log cleanup"
CLEANUP_FUNCTION = "notifications.maintenance.purge_finished_tasks"

# Django-Q's Minutes type stores the interval in a PositiveSmallIntegerField (max 32767), so
# the longest seedable interval is 32767 minutes ≈ 546 hours. Anything larger is clamped.
MAX_INTERVAL_HOURS = 546


def _interval_hours():
    """Cleanup interval in whole hours from settings, clamped to a safe 1..546 range."""
    try:
        value = int(getattr(settings, "Q_TASK_CLEANUP_INTERVAL_HOURS", 1))
    except (TypeError, ValueError):
        value = 1
    return max(1, min(value, MAX_INTERVAL_HOURS))


def _schedule_defaults(hours):
    """Django-Q schedule fields for an interval of ``hours`` hours.

    One hour uses the native Hourly type (the scheduler advances it by one hour and aligns to
    its ``next_run``); longer intervals use the Minutes type, which accepts any interval — so
    24 means "every 24 hours from the seed time", 6 means every six hours, and so on.
    """
    if hours == 1:
        return {"schedule_type": "H", "minutes": None}  # django_q.models.Schedule.HOURLY
    return {"schedule_type": "I", "minutes": hours * 60}  # Schedule.MINUTES


def create_schedule(apps, schema_editor):
    Schedule = apps.get_model("django_q", "Schedule")
    # Start at the next full hour, so a deploy at 18:32 first cleans at 19:00 and then hourly.
    next_run = timezone.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    Schedule.objects.update_or_create(
        name=SCHEDULE_NAME,
        defaults={
            "func": CLEANUP_FUNCTION,
            **_schedule_defaults(_interval_hours()),
            "repeats": -1,
            "next_run": next_run,
            "cluster": None,
        },
    )


def remove_schedule(apps, schema_editor):
    Schedule = apps.get_model("django_q", "Schedule")
    Schedule.objects.filter(name=SCHEDULE_NAME).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0003_schedule_notification_sweep"),
        ("django_q", "0014_schedule_cluster"),
    ]

    operations = [
        migrations.RunPython(create_schedule, remove_schedule),
    ]
