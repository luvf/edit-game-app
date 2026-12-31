from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.CreateModel(
            name="Right",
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
            ],
            options={
                "permissions": (
                    ("edit_content", "Edit tournaments, games, cuts and metadata"),
                    ("create_tournament", "Create a tournament"),
                    ("delete_content", "Delete tournaments, games and their files"),
                    ("youtube_read", "Read the YouTube data kept here"),
                    (
                        "youtube_write",
                        "Update the videos on YouTube (description, thumbnail)",
                    ),
                    (
                        "youtube_refresh",
                        "Read the channels again from YouTube (costs quota)",
                    ),
                    ("run_render", "Queue and run renders, archives and proxies"),
                    ("run_ml_cut", "Run the automatic cut"),
                    (
                        "manage_training",
                        "Retrain the models and put them in production",
                    ),
                ),
                "managed": False,
                "default_permissions": (),
            },
        ),
    ]
