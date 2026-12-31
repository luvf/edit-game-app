"""App config for accounts."""

from __future__ import annotations

from typing import Any

from django.apps import AppConfig
from django.db.models.signals import post_migrate


def sync_roles(sender: AppConfig, using: str = "default", **kwargs: Any) -> None:
    """Make the roles that do not exist yet, with their starting rights.

    A role that exists is left as the admin set it.
    """
    _ = kwargs
    from django.contrib.auth.management import create_permissions
    from django.contrib.auth.models import Group, Permission

    from accounts.rights import APP_LABEL, ROLES

    create_permissions(sender, verbosity=0, using=using)
    for name, rights in ROLES.items():
        group, created = Group.objects.using(using).get_or_create(name=name)
        if created:
            group.permissions.set(
                Permission.objects.using(using).filter(
                    content_type__app_label=APP_LABEL, codename__in=rights
                )
            )


class AccountsConfig(AppConfig):
    """Accounts app config."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self) -> None:
        """Make the roles after each migrate."""
        post_migrate.connect(sync_roles, sender=self)
