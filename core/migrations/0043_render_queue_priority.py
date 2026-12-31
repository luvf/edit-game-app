"""Give render queue jobs a priority, filled from their type for existing ones."""

import django.core.validators
from django.db import migrations, models

#: The defaults of `DEFAULT_PRIORITIES`, frozen as they were when added.
PRIORITIES = {"ML_CUT": 2, "GEN_CUT": 2, "GAME_ARCHIVE": 4}


def fill_priorities(apps, schema_editor):
    """Set each existing job to its type's default priority."""
    item = apps.get_model("core", "RenderQueueItemBase")
    for job_type, priority in PRIORITIES.items():
        item.objects.filter(job_type=job_type).update(priority=priority)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0042_render_queue_cut_bare"),
    ]

    operations = [
        migrations.AddField(
            model_name="renderqueueitembase",
            name="priority",
            field=models.PositiveSmallIntegerField(
                default=3,
                help_text="0 passe en premier, 5 en dernier. Le 0 est réservé à un choix de l'utilisateur.",
                validators=[django.core.validators.MaxValueValidator(5)],
            ),
            preserve_default=False,
        ),
        migrations.RunPython(fill_priorities, migrations.RunPython.noop),
        # A new job has no priority until it is saved, which picks its type's.
        migrations.AlterField(
            model_name="renderqueueitembase",
            name="priority",
            field=models.PositiveSmallIntegerField(
                default=None,
                help_text="0 passe en premier, 5 en dernier. Le 0 est réservé à un choix de l'utilisateur.",
                validators=[django.core.validators.MaxValueValidator(5)],
            ),
        ),
    ]
