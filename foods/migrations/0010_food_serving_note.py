from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("foods", "0009_delete_sitesetting_state"),
    ]

    operations = [
        migrations.AddField(
            model_name="food",
            name="serving_note",
            field=models.CharField(
                blank=True,
                help_text="Short note shown with the dish, e.g. 'Naan, Salad & Sauce Included'.",
                max_length=200,
            ),
        ),
    ]
