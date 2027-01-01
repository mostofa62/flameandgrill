"""No-op migration.

The former Django-Q task-log cleanup schedule was removed.
This migration is intentionally empty to preserve migration history.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0003_schedule_notification_sweep"),
    ]

    operations = []
