from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("foods", "0008_sitesetting_order_page_default_size_and_more"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[migrations.DeleteModel(name="SiteSetting")],
        ),
    ]
