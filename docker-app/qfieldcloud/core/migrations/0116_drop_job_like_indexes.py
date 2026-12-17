from django.db import migrations, models


class Migration(migrations.Migration):
    """Drop the redundant `_like` indexes of `Job.status` and `Job.container_id`.

    The regular indexes already exist in the database under the same names, so they are
    added only to the Django state. Otherwise Django would drop and recreate them.
    """

    # `DROP INDEX CONCURRENTLY` cannot run inside a transaction
    atomic = False

    dependencies = [
        ("core", "0115_alter_person_remaining_invitations"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="job",
                    name="status",
                    field=models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("queued", "Queued"),
                            ("started", "Started"),
                            ("finished", "Finished"),
                            ("stopped", "Stopped"),
                            ("failed", "Failed"),
                        ],
                        default="pending",
                        max_length=32,
                    ),
                ),
                migrations.AlterField(
                    model_name="job",
                    name="container_id",
                    field=models.CharField(blank=True, default="", max_length=64),
                ),
                migrations.AddIndex(
                    model_name="job",
                    index=models.Index(
                        fields=["status"], name="core_job_status_ce8f16d2"
                    ),
                ),
                migrations.AddIndex(
                    model_name="job",
                    index=models.Index(
                        fields=["container_id"], name="core_job_container_id_02ae8de4"
                    ),
                ),
            ],
        ),
        migrations.RunSQL(
            sql="DROP INDEX CONCURRENTLY IF EXISTS core_job_status_ce8f16d2_like",
            reverse_sql="CREATE INDEX CONCURRENTLY IF NOT EXISTS core_job_status_ce8f16d2_like ON core_job (status varchar_pattern_ops)",
        ),
        migrations.RunSQL(
            sql="DROP INDEX CONCURRENTLY IF EXISTS core_job_container_id_02ae8de4_like",
            reverse_sql="CREATE INDEX CONCURRENTLY IF NOT EXISTS core_job_container_id_02ae8de4_like ON core_job (container_id varchar_pattern_ops)",
        ),
    ]
