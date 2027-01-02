from django.db import migrations, models
import siteconfig.models


class Migration(migrations.Migration):
    dependencies = [
        ("siteconfig", "0002_add_contact_footer_and_json_hours"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AlterField(
                    model_name="sitesetting",
                    name="opening_hours",
                    field=models.JSONField(blank=True, default=siteconfig.models.default_opening_hours),
                ),
            ],
        ),
    ]
