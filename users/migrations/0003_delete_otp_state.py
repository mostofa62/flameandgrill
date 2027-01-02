from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("users", "0002_otpsetting_otpchallenge"),
        ("otp", "0001_initial"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.DeleteModel(name="OtpChallenge"),
                migrations.DeleteModel(name="OtpSetting"),
            ],
        ),
    ]
