"""The rights of the app, and the roles that group them.

One right per sensitive action: the API asks for it (`api.permissions`), the
front hides what the user may not do (`/api/auth/me/`). Roles are Django
groups, made once and then kept as the admin leaves them.
"""

from __future__ import annotations

from typing import Final

#: Every right, with what it allows. The codename is the key.
RIGHTS: Final[dict[str, str]] = {
    "edit_content": "Edit tournaments, games, cuts and metadata",
    "create_tournament": "Create a tournament",
    "delete_content": "Delete tournaments, games and their files",
    "youtube_read": "Read the YouTube data kept here",
    "youtube_write": "Update the videos on YouTube (description, thumbnail)",
    "youtube_upload": "Upload a render to YouTube (private or unlisted)",
    "youtube_refresh": "Read the channels again from YouTube (costs quota)",
    "run_render": "Queue and run renders, archives and proxies",
    "run_ml_cut": "Run the automatic cut",
    "manage_training": "Retrain the models and put them in production",
}

#: The roles: the rights each one starts with.
ROLES: Final[dict[str, tuple[str, ...]]] = {
    "admin": tuple(RIGHTS),
    "editor": (
        "edit_content",
        "create_tournament",
        "youtube_read",
        "youtube_write",
        "youtube_upload",
        "youtube_refresh",
        "run_render",
        "run_ml_cut",
    ),
}

#: The right every change (POST, PUT, PATCH, DELETE) needs when none is named.
WRITE_RIGHT: Final = "edit_content"

APP_LABEL: Final = "accounts"


def perm_name(right: str) -> str:
    """Return the Django permission name of a right."""
    return f"{APP_LABEL}.{right}"
