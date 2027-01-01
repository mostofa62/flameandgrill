"""No-op migration.

The former Django-Q notification sweep schedule was removed.
This migration is intentionally empty to preserve migration history.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0002_notification"),
    ]

    operations = []
