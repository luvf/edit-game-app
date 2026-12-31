"""App configs of the project itself."""

from __future__ import annotations

from django.contrib.admin.apps import AdminConfig as DjangoAdminConfig


class AdminConfig(DjangoAdminConfig):
    """Use the site of the project as `admin.site`."""

    default_site = "edit_game.admin_site.JuggerAdminSite"
