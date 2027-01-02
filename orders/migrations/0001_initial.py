from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="OrderSetting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("delivery_enabled", models.BooleanField(default=True, verbose_name="Enable delivery")),
                ("takeaway_enabled", models.BooleanField(default=True, verbose_name="Enable takeaway")),
                ("dine_in_enabled", models.BooleanField(default=True, verbose_name="Enable dine-in")),
            ],
            options={
                "verbose_name": "order setting",
                "verbose_name_plural": "order settings",
            },
        ),
    ]
