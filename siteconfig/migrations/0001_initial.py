from django.db import migrations, models
import siteconfig.models


def create_if_missing(apps, schema_editor):
    table = "foods_sitesetting"
    if table in schema_editor.connection.introspection.table_names():
        return
    SiteSetting = apps.get_model("siteconfig", "SiteSetting")
    schema_editor.create_model(SiteSetting)


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("foods", "0009_delete_sitesetting_state"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(create_if_missing, migrations.RunPython.noop),
            ],
            state_operations=[
                migrations.CreateModel(
                    name="SiteSetting",
                    fields=[
                        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                        ("site_name", models.CharField(default="Flame & Grill Smokehouse", max_length=120)),
                        ("tagline", models.CharField(default="Charcoal-grilled favourites, delivered while they're still sizzling.", max_length=200)),
                        ("currency", models.CharField(choices=[("BDT", "Bangladeshi taka (?)"), ("AUD", "Australian dollar ($)")], default="AUD", help_text="Sets the price symbol and which country's mobile numbers the storefront accepts.", max_length=3)),
                        ("contact_phone", models.CharField(blank=True, max_length=50)),
                        ("contact_email", models.EmailField(blank=True, max_length=254)),
                        ("address", models.CharField(blank=True, max_length=255)),
                        ("footer_markup", models.TextField(blank=True, default="", help_text="Optional footer HTML/markup shown on the storefront (contact, social links, notes).")),
                        ("opening_hours", models.JSONField(blank=True, default=siteconfig.models.default_opening_hours)),
                        ("order_page_sizes", models.CharField(default="10, 25, 50", help_text="Choices offered on the My orders page, comma-separated: 10, 25, 50.", max_length=40, verbose_name="orders per page")),
                        ("order_page_default_size", models.PositiveIntegerField(default=10, help_text="Default My orders page size. Must be one of the choices above.", verbose_name="default orders per page")),
                    ],
                    options={
                        "verbose_name": "site setting",
                        "verbose_name_plural": "site settings",
                        "db_table": "foods_sitesetting",
                    },
                ),
            ],
        ),
    ]
