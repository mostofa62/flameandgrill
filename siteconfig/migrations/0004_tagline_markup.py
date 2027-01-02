from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("siteconfig", "0003_state_opening_hours_json"),
    ]

    operations = [
        migrations.AlterField(
            model_name="sitesetting",
            name="tagline",
            field=models.TextField(
                blank=True,
                default="Charcoal-grilled favourites, delivered while they're still sizzling.",
                help_text="HTML/markup shown in the storefront hero and footer, e.g. <em>Smoky</em> favourites or a <br> line break.",
            ),
        ),
    ]
