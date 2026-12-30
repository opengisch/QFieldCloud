from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):
    """Drop the redundant `_like` index of `Delta.last_status`.

    Removing `db_index=True` drops both the regular and the `_like` index, so a new regular index is added first.
    """

    # `CREATE INDEX CONCURRENTLY` cannot run inside a transaction
    atomic = False

    dependencies = [
        ("core", "0118_drop_created_at_indexes"),
    ]

    operations = [
        AddIndexConcurrently(
            model_name="delta",
            index=models.Index(
                fields=["last_status"],
                name="core_delta_last_status_idx",
            ),
        ),
        migrations.AlterField(
            model_name="delta",
            name="last_status",
            field=models.CharField(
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
    ]
