from django.db import migrations

RIGHT = "youtube_upload"
LABEL = "Upload a render to YouTube (private or unlisted)"
ROLES = ("admin", "editor")


def give_the_right(apps, schema_editor):
    """Add the new right to the roles that exist: they are made once, never reset."""
    from django.contrib.auth.management import create_permissions

    # The historical app config has no `models_module`, which this reads.
    config = apps.get_app_config("accounts")
    config.models_module = True
    create_permissions(config, apps=apps, verbosity=0)
    config.models_module = None
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")
    permission = Permission.objects.filter(
        content_type__app_label="accounts", codename=RIGHT
    ).first()
    if permission is None:
        return
    for group in Group.objects.filter(name__in=ROLES):
        group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="right",
            options={
                "default_permissions": (),
                "managed": False,
                "permissions": (
                    ("edit_content", "Edit tournaments, games, cuts and metadata"),
                    ("create_tournament", "Create a tournament"),
                    ("delete_content", "Delete tournaments, games and their files"),
                    ("youtube_read", "Read the YouTube data kept here"),
                    (
                        "youtube_write",
                        "Update the videos on YouTube (description, thumbnail)",
                    ),
                    ("youtube_upload", LABEL),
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
            },
        ),
        migrations.RunPython(give_the_right, migrations.RunPython.noop),
    ]
