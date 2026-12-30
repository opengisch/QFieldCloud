import uuid
from datetime import datetime
from typing import cast

from django.contrib.gis.db import models
from django.db.models.aggregates import Count
from django.db.models.fields.json import JSONField
from django.utils.translation import gettext as _

from qfieldcloud.core.fields import DynamicStorageFileField
from qfieldcloud.core.models import User
from qfieldcloud.delta.enums import DeltaMethod, DeltaStatus


class Delta(models.Model):
    Method = DeltaMethod
    Status = DeltaStatus

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    deltafile_id = models.UUIDField(db_index=True)
    client_id = models.UUIDField(null=False, db_index=True, editable=False)
    project = models.ForeignKey(
        "project.Project",
        on_delete=models.CASCADE,
        related_name="deltas",
    )
    content = JSONField()
    last_status = models.CharField(
        choices=Status.choices,
        default=Status.PENDING,
        max_length=32,
    )
    last_feedback = JSONField(null=True)
    last_modified_pk = models.TextField(null=True)
    last_apply_attempt_at = models.DateTimeField(null=True)
    last_apply_attempt_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_deltas",
    )
    old_geom = models.GeometryField(null=True, srid=4326, dim=4)
    new_geom = models.GeometryField(null=True, srid=4326, dim=4)

    jobs_to_apply = models.ManyToManyField(
        to="core.ApplyJob",
        through="core.ApplyJobDelta",
    )

    class Meta:
        indexes = [
            # Lets the active users query read only the index, not the table.
            models.Index(
                fields=["created_at", "created_by"],
                name="core_delta_created_at_by_idx",
            ),
            models.Index(fields=["last_status"], name="core_delta_last_status_idx"),
            # Speeds up finding the deltas of a project in a given period.
            models.Index(
                fields=["project", "created_at"],
                name="core_delta_project_created_idx",
            ),
        ]

    def __str__(self):
        return str(self.id) + ", project: " + str(self.project.id)

    @staticmethod
    def get_status_summary(filters=None):
        if filters is None:
            filters = {}

        rows = (
            Delta.objects.filter(**filters)
            .values("last_status")
            .annotate(count=Count("last_status"))
            .order_by()
        )

        rows_as_dict = {}
        for r in rows:
            rows_as_dict[r["last_status"]] = r["count"]

        counts = {}
        for status, _name in Delta.Status.choices:
            counts[status] = rows_as_dict.get(status, 0)

        return counts

    @property
    def short_id(self):
        return str(self.id)[0:8]

    @property
    def method(self):
        return self.content.get("method")


def get_faulty_deltafile_upload_to(
    instance: models.Model,
    filename: str,
) -> str:
    instance = cast("FaultyDeltaFile", instance)
    key = f"{datetime.now().isoformat()}-{filename}"
    return f"projects/{instance.project.id}/deltafiles/{key}"


class FaultyDeltaFile(models.Model):
    class Meta:
        verbose_name = "Faulty deltafile"

    # The deltafile id if parseable UUID value
    deltafile_id = models.UUIDField(_("Deltafile ID"), editable=False, null=True)

    # The deltafile contents as submitted from the client. It might contain non-valid JSON.
    deltafile = DynamicStorageFileField(
        _("Deltafile"),
        upload_to=get_faulty_deltafile_upload_to,
        # the s3 storage has 1024 bytes (not chars!) limit: https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-keys.html
        max_length=1024,
        null=False,
        blank=False,
    )

    # Time when processing the deltafile failed and the faulty deltafile was created
    created_at = models.DateTimeField(auto_now_add=True)

    # Project that the faulty deltafile was attempted to be uploaded to
    project = models.ForeignKey(
        "project.Project",
        on_delete=models.SET_NULL,
        related_name="faulty_deltafiles",
        null=True,
    )

    # User agent of the client that attempted to upload the faulty deltafile
    user_agent = models.CharField(
        max_length=255,
        blank=True,
        null=True,
    )

    # Traceback of the exception that occurred while processing the deltafile
    traceback = models.TextField(
        blank=True,
        null=True,
    )

    def _get_file_storage_name(self) -> str:
        # Use same storage as project
        return self.project.file_storage
