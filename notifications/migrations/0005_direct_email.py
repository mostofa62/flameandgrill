"""Switch to direct email (Gmail API / SMTP / console) and drop the notification and queue tables."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0004_schedule_task_cleanup"),
    ]

    operations = [
        migrations.AlterField(
            model_name="emailsetting",
            name="from_address",
            field=models.EmailField(
                blank=True,
                help_text="The address customers see, and the Gmail account that sends the messages.",
                max_length=254,
                verbose_name="from address",
            ),
        ),
        migrations.AlterField(
            model_name="emailsetting",
            name="mode",
            field=models.CharField(
                choices=[
                    ("console", "Console (write to the server log, never really send)"),
                    ("gmail_api", "Google Gmail API (HTTPS - works on Render)"),
                    ("smtp", "SMTP server (works on VPS / paid plans)"),
                ],
                default="console",
                help_text="Use Google Gmail API on Render; SMTP is blocked there.",
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="emailsetting",
            name="google_client_id",
            field=models.CharField(
                blank=True,
                help_text=(
                    "OAuth client ID (Web application) from Google Cloud Console -> "
                    "APIs & Services -> Credentials."
                ),
                max_length=255,
                verbose_name="Google OAuth client ID",
            ),
        ),
        migrations.AddField(
            model_name="emailsetting",
            name="google_client_secret",
            field=models.CharField(
                blank=True,
                help_text=(
                    "Write-only. Leave empty to keep the secret already stored, or set "
                    "GOOGLE_CLIENT_SECRET in the environment."
                ),
                max_length=255,
                verbose_name="Google OAuth client secret",
            ),
        ),
        migrations.AddField(
            model_name="emailsetting",
            name="google_refresh_token",
            field=models.CharField(
                blank=True,
                help_text=(
                    "Write-only. Leave empty to keep the token already stored, or set "
                    "GOOGLE_REFRESH_TOKEN in the environment."
                ),
                max_length=512,
                verbose_name="Google OAuth refresh token",
            ),
        ),
        migrations.DeleteModel(name="Notification"),
        migrations.RunSQL(
            sql=(
                "DROP TABLE IF EXISTS django_q_schedule; "
                "DROP TABLE IF EXISTS django_q_task; "
                "DROP TABLE IF EXISTS django_q_ormbroker; "
                "DROP TABLE IF EXISTS django_q_cluster;"
            ),
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
