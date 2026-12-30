import uuid

import django.contrib.gis.db.models.fields
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import qfieldcloud.core.fields
import qfieldcloud.delta.models

MOVED_MODELS = ("delta", "faultydeltafile")


def move_content_types(apps, schema_editor):
    """Move the content types of the models from the `core` to the `delta` app.

    They are renamed in place, before `post_migrate` creates new ones, so everything that
    references them (permissions, audit log, ...) is preserved.
    """
    ContentType = apps.get_model("contenttypes", "ContentType")
    ContentType.objects.filter(app_label="core", model__in=MOVED_MODELS).update(
        app_label="delta"
    )


def reverse_move_content_types(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    ContentType.objects.filter(app_label="delta", model__in=MOVED_MODELS).update(
        app_label="core"
    )


class Migration(migrations.Migration):
    """Add the models moved from the `core` app to the Django state only.

    The tables already exist and are renamed in `core/migrations/0122_move_delta_models.py`.
    """

    initial = True

    dependencies = [
        ("contenttypes", "0002_remove_content_type_name"),
        ("core", "0121_detach_delta_from_apply_job"),
        ("project", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    state_operations = [
        migrations.CreateModel(
            name="Delta",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("deltafile_id", models.UUIDField(db_index=True)),
                ("client_id", models.UUIDField(db_index=True, editable=False)),
                ("content", models.JSONField()),
                (
                    "last_status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("started", "Started"),
                            ("applied", "Applied"),
                            ("conflict", "Conflict"),
                            ("not_applied", "Not_applied"),
                            ("error", "Error"),
                            ("ignored", "Ignored"),
                            ("unpermitted", "Unpermitted"),
                        ],
                        default="pending",
                        max_length=32,
                    ),
                ),
                ("last_feedback", models.JSONField(null=True)),
                ("last_modified_pk", models.TextField(null=True)),
                ("last_apply_attempt_at", models.DateTimeField(null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True, db_index=True)),
                (
                    "old_geom",
                    django.contrib.gis.db.models.fields.GeometryField(
                        dim=4, null=True, srid=4326
                    ),
                ),
                (
                    "new_geom",
                    django.contrib.gis.db.models.fields.GeometryField(
                        dim=4, null=True, srid=4326
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="uploaded_deltas",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "last_apply_attempt_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "project",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="deltas",
                        to="project.project",
                    ),
                ),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["created_at", "created_by"],
                        name="core_delta_created_at_by_idx",
                    ),
                    models.Index(
                        fields=["last_status"],
                        name="core_delta_last_status_idx",
                    ),
                    models.Index(
                        fields=["project", "created_at"],
                        name="core_delta_project_created_idx",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="FaultyDeltaFile",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "deltafile_id",
                    models.UUIDField(
                        editable=False, null=True, verbose_name="Deltafile ID"
                    ),
                ),
                (
                    "deltafile",
                    qfieldcloud.core.fields.DynamicStorageFileField(
                        max_length=1024,
                        upload_to=qfieldcloud.delta.models.get_faulty_deltafile_upload_to,
                        verbose_name="Deltafile",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("user_agent", models.CharField(blank=True, max_length=255, null=True)),
                ("traceback", models.TextField(blank=True, null=True)),
                (
                    "project",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="faulty_deltafiles",
                        to="project.project",
                    ),
                ),
            ],
            options={
                "verbose_name": "Faulty deltafile",
            },
        ),
    ]

    operations = [
        migrations.RunPython(move_content_types, reverse_move_content_types),
        migrations.SeparateDatabaseAndState(state_operations=state_operations),
    ]
