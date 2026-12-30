from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):
    """Add `(created_at, created_by)` indexes to `Job` and `Delta` to speed up the active users query."""

    # `CREATE INDEX CONCURRENTLY` cannot run inside a transaction
    atomic = False

    dependencies = [
        ("core", "0116_drop_job_like_indexes"),
    ]

    operations = [
        AddIndexConcurrently(
            model_name="job",
            index=models.Index(
                fields=["created_at", "created_by"],
                name="core_job_created_at_by_idx",
            ),
        ),
        AddIndexConcurrently(
            model_name="delta",
            index=models.Index(
                fields=["created_at", "created_by"],
                name="core_delta_created_at_by_idx",
            ),
        ),
    ]
