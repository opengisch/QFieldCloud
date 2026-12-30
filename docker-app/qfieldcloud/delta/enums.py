from enum import StrEnum

from django.db import models
from django.utils.translation import gettext as _


class DeltaMethod(StrEnum):
    CREATE = "create"
    DELETE = "delete"
    PATCH = "patch"


class DeltaStatus(models.TextChoices):
    PENDING = "pending", _("Pending")
    STARTED = "started", _("Started")
    APPLIED = "applied", _("Applied")
    CONFLICT = "conflict", _("Conflict")
    NOT_APPLIED = "not_applied", _("Not_applied")
    ERROR = "error", _("Error")
    IGNORED = "ignored", _("Ignored")
    UNPERMITTED = "unpermitted", _("Unpermitted")
