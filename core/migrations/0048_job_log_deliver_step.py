from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0047_job_log"),
    ]

    operations = [
        migrations.RenameField(
            model_name="joblog",
            old_name="copy_seconds",
            new_name="deliver_seconds",
        ),
        migrations.AlterField(
            model_name="joblog",
            name="deliver_seconds",
            field=models.FloatField(blank=True, null=True),
        ),
    ]
