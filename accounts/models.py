"""The rights are Django permissions, held by a model without a table."""

from django.db import models

from accounts.rights import RIGHTS


class Right(models.Model):
    """Holds the permissions of `accounts.rights.RIGHTS`; never stored."""

    class Meta:
        """Model metadata."""

        managed = False
        default_permissions = ()
        permissions = tuple(RIGHTS.items())
