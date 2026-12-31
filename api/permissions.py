"""The right each action of the API needs.

A right named `PUBLIC` lets anyone in, signed in or not: only for what is fine to
show a visitor.

A viewset names its rights in `rights`, action by action
(`{"upload_description": "youtube_write"}`). An action it does not name needs
nothing beyond a signed-in user when it only reads, and `edit_content` when it
changes something.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rest_framework.permissions import SAFE_METHODS, BasePermission

from accounts.rights import WRITE_RIGHT, perm_name

if TYPE_CHECKING:
    from rest_framework.request import Request


#: The "right" of an action open to visitors without an account.
PUBLIC = "public"


def required_right(view: Any, request: Request) -> str | None:
    """Return the right this request needs, or none."""
    rights: dict[str, str | None] = getattr(view, "rights", {})
    action = getattr(view, "action", None)
    if action in rights:
        return rights[action]
    return None if request.method in SAFE_METHODS else WRITE_RIGHT


class ActionRights(BasePermission):
    """A signed-in user holding the right the action needs."""

    def has_permission(self, request: Request, view: Any) -> bool:
        """Say whether the user may do this."""
        right = required_right(view, request)
        if right == PUBLIC:
            return True
        user = request.user
        if not (user and user.is_authenticated and user.is_active):
            return False
        return right is None or user.has_perm(perm_name(right))
