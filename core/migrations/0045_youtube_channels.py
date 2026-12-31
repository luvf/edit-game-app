"""YouTube channels, a quota log, and the target video of a metadata.

Every existing YouTube video goes to JuggerParis, the only channel so far,
which keeps the token file and the CHANNEL_ID used until now.
"""

import os

import django.db.models.deletion
from django.db import migrations, models

import core.models.media

DEFAULT_CHANNEL_NAME = "JuggerParis"


def create_default_channel(apps, schema_editor):
    """Make JuggerParis and put every YouTube video on it."""
    _ = schema_editor
    YTChannel = apps.get_model("core", "YTChannel")
    YTVideo = apps.get_model("core", "YTVideo")
    channel, _ = YTChannel.objects.get_or_create(
        name=DEFAULT_CHANNEL_NAME,
        defaults={"is_default": True, "channel_id": os.getenv("CHANNEL_ID", "")},
    )
    YTVideo.objects.filter(channel__isnull=True).update(channel=channel)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0044_ytvideo_scheduled"),
    ]

    operations = [
        migrations.CreateModel(
            name="YTChannel",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("name", models.CharField(max_length=100, unique=True)),
                ("channel_id", models.CharField(blank=True, default="", max_length=50)),
                (
                    "token_file",
                    models.CharField(blank=True, default="", max_length=255),
                ),
                ("is_default", models.BooleanField(default=False)),
            ],
            options={
                "db_table": "miniatures_ytchannel",
                "ordering": ("-is_default", "name"),
            },
        ),
        migrations.CreateModel(
            name="YTApiCall",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("method", models.CharField(max_length=50)),
                ("units", models.PositiveIntegerField()),
                (
                    "channel",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="api_calls",
                        to="core.ytchannel",
                    ),
                ),
            ],
            options={"db_table": "miniatures_ytapicall"},
        ),
        migrations.AddField(
            model_name="ytvideo",
            name="channel",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="videos",
                to="core.ytchannel",
            ),
        ),
        migrations.RunPython(create_default_channel, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="ytvideo",
            name="channel",
            field=models.ForeignKey(
                default=core.models.media.default_channel_pk,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="videos",
                to="core.ytchannel",
            ),
        ),
        migrations.AddField(
            model_name="videometadata",
            name="yt_target",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="core.ytvideo",
            ),
        ),
    ]
