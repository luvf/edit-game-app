"""The admin site: the index lists the tables by theme, not by app."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib import admin
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.http import HttpRequest

#: The sections of the index, in order, each with the models it holds in order
#: (as "app_label.ModelName"). A model listed nowhere goes to the last section,
#: so a new model is never hidden.
SECTIONS: tuple[tuple[str, Any, tuple[str, ...]], ...] = (
    (
        "tournaments",
        _("Tournaments and games"),
        (
            "core.Tournament",
            "core.Game",
            "core.Cut",
            "core.Team",
            "core.Video",
            "core.VideoFile",
        ),
    ),
    (
        "cards",
        _("SD cards"),
        (
            "core.CardImport",
            "core.CardTake",
            "core.TakeAnalysis",
            "core.GameProposal",
            "core.SplitPreview",
        ),
    ),
    (
        "renders",
        _("Renders"),
        (
            "core.RenderQueueItemCut",
            "core.RenderQueueItemProxy",
            "core.RenderQueueItemArchive",
            "core.RenderQueueItemGenCut",
            "core.JobLog",
            "core.DiskCheck",
        ),
    ),
    (
        "youtube",
        _("YouTube"),
        ("core.YTVideo", "core.YTChannel", "core.YTApiKey"),
    ),
    (
        "accounts",
        _("Accounts"),
        ("auth.User", "auth.Group"),
    ),
)
OTHER_SECTION = ("other", _("Other"))


class JuggerAdminSite(admin.AdminSite):
    """An admin whose index groups the tables by theme."""

    def get_app_list(
        self, request: HttpRequest, app_label: str | None = None
    ) -> list[dict[str, Any]]:
        """Return the sections of the index (the apps for the page of one app)."""
        apps = super().get_app_list(request, app_label)
        if app_label is not None:
            return apps
        by_name = {
            f"{app['app_label']}.{model['object_name']}": model
            for app in apps
            for model in app["models"]
        }
        sections = []
        for key, name, names in SECTIONS:
            models = [by_name.pop(n) for n in names if n in by_name]
            if models:
                sections.append(self._section(key, name, models))
        if by_name:
            sections.append(self._section(*OTHER_SECTION, list(by_name.values())))
        return sections

    @staticmethod
    def _section(key: str, name: Any, models: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "name": name,
            "app_label": key,
            "app_url": "",
            "has_module_perms": True,
            "models": models,
        }
