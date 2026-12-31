"""The users in the admin: a role and some channels, not a list of permissions.

Django lists every permission of every model; here a user gets a *role* (a
group), and a role holds only the few rights of `accounts.rights`.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.forms import UserChangeForm
from django.contrib.auth.models import Group, Permission
from django.utils.translation import gettext_lazy as _

from accounts.rights import APP_LABEL, RIGHTS
from core.models.media import YTChannel

User = get_user_model()


class RightField(forms.ModelMultipleChoiceField):
    """The rights of a role, named by what they allow."""

    def label_from_instance(self, obj: Any) -> str:
        """Return the sentence of the right, not `accounts | right | name`."""
        return f"{RIGHTS.get(obj.codename, obj.name)} ({obj.codename})"


class RoleForm(forms.ModelForm):  # type: ignore[type-arg]
    """A role: its name and its rights."""

    permissions = RightField(
        queryset=Permission.objects.filter(content_type__app_label=APP_LABEL),
        required=False,
        widget=admin.widgets.FilteredSelectMultiple(_("rights"), is_stacked=False),
    )

    class Meta:
        """Form metadata."""

        model = Group
        fields = ("name", "permissions")


class UserForm(UserChangeForm):  # type: ignore[type-arg]
    """A user, with the YouTube channels they may act on."""

    youtube_channels = forms.ModelMultipleChoiceField(
        queryset=YTChannel.objects.all(),
        required=False,
        widget=admin.widgets.FilteredSelectMultiple(
            _("YouTube channels"), is_stacked=False
        ),
        help_text=_("The channels this user may update. A superuser has them all."),
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Start from the channels the user already has."""
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields[
                "youtube_channels"
            ].initial = self.instance.youtube_channels.all()

    def save(self, commit: bool = True) -> Any:  # noqa: FBT001, FBT002
        """Save the user, then their channels."""
        user = super().save(commit=commit)
        if commit:
            self._save_channels(user)
        else:
            old_save_m2m = self.save_m2m

            def save_m2m() -> None:
                old_save_m2m()
                self._save_channels(user)

            self.save_m2m = save_m2m  # type: ignore[method-assign]
        return user

    def _save_channels(self, user: Any) -> None:
        user.youtube_channels.set(self.cleaned_data["youtube_channels"])


class AccountUserAdmin(UserAdmin):  # type: ignore[type-arg]
    """Users: who they are, their role, their channels."""

    form = UserForm
    list_display = ("username", "email", "roles", "is_active", "is_superuser")
    list_filter = ("is_active", "is_superuser", "groups")
    filter_horizontal = ("groups",)
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        (_("Personal info"), {"fields": ("first_name", "last_name", "email")}),
        (
            _("Access"),
            {
                "fields": ("is_active", "groups", "youtube_channels"),
                "description": _("A role (admin, editor) says what the user may do."),
            },
        ),
        (
            _("Administrator"),
            {
                "classes": ("collapse",),
                "fields": ("is_staff", "is_superuser"),
                "description": _(
                    "Staff may open this admin. A superuser may do everything."
                ),
            },
        ),
    )

    @admin.display(description=_("Roles"))
    def roles(self, user: Any) -> str:
        """Return the roles of the user, for the list."""
        return ", ".join(group.name for group in user.groups.all())


class RoleAdmin(GroupAdmin):
    """Roles: a name and the rights it gives."""

    form = RoleForm
    list_display = ("name", "rights")
    fields = ("name", "permissions")

    @admin.display(description=_("Rights"))
    def rights(self, group: Any) -> str:
        """Return the codenames of the rights of the role, for the list."""
        return ", ".join(
            sorted(
                group.permissions.filter(content_type__app_label=APP_LABEL).values_list(
                    "codename", flat=True
                )
            )
        )


admin.site.unregister(User)
admin.site.unregister(Group)
admin.site.register(User, AccountUserAdmin)
admin.site.register(Group, RoleAdmin)
