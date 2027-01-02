from django.conf import settings
import django.core.validators
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("users", "0002_otpsetting_otpchallenge"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name="OtpSetting",
                    fields=[
                        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                        ("enabled", models.BooleanField(default=True, help_text="Off leaves the storefront page asking for the new password only, and nothing is emailed.", verbose_name="email a code before a password changes")),
                        ("code_length", models.PositiveSmallIntegerField(default=6, help_text="How many digits the code has.", validators=[django.core.validators.MinValueValidator(4), django.core.validators.MaxValueValidator(10)])),
                        ("expires_minutes", models.PositiveSmallIntegerField(default=5, help_text="How long one code is accepted for.", validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(60)])),
                        ("resend_seconds", models.PositiveSmallIntegerField(default=60, help_text="Wait between two codes for the same account. Zero lets the page ask as often as it likes.", validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(600)])),
                        ("max_verify_attempts", models.PositiveSmallIntegerField(default=5, help_text="Wrong entries a code survives before it is burnt and another one has to be emailed.", validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(20)])),
                        ("max_sends_per_day", models.PositiveSmallIntegerField(default=10, help_text="Codes one account may be sent in a rolling 24 hours.", validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(100)])),
                    ],
                    options={"verbose_name": "password code settings", "verbose_name_plural": "password code settings", "db_table": "users_otpsetting"},
                ),
                migrations.CreateModel(
                    name="OtpChallenge",
                    fields=[
                        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                        ("purpose", models.CharField(choices=[("password_change", "Changing a password")], default="password_change", max_length=32)),
                        ("code_hash", models.CharField(max_length=255)),
                        ("expires_at", models.DateTimeField(db_index=True)),
                        ("verify_attempts", models.PositiveSmallIntegerField(default=0)),
                        ("consumed_at", models.DateTimeField(blank=True, null=True)),
                        ("created_at", models.DateTimeField(auto_now_add=True)),
                        ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="otp_challenges", to=settings.AUTH_USER_MODEL)),
                    ],
                    options={"verbose_name": "password code", "verbose_name_plural": "password codes", "ordering": ("-created_at",), "db_table": "users_otpchallenge"},
                ),
                migrations.AddIndex(
                    model_name="otpchallenge",
                    index=models.Index(fields=["user", "purpose", "consumed_at"], name="otp_current_lookup"),
                ),
            ],
        ),
    ]
