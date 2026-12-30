from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):
    """Add a `(project, created_at)` index to `Delta` to speed up finding the deltas of a project in a given period."""

    # `CREATE INDEX CONCURRENTLY` cannot run inside a transaction
    atomic = False

    dependencies = [
        ("core", "0119_drop_delta_last_status_like_index"),
    ]

    operations = [
        AddIndexConcurrently(
            model_name="delta",
            index=models.Index(
                fields=["project", "created_at"],
                name="core_delta_project_created_idx",
            ),
        ),
    ]
