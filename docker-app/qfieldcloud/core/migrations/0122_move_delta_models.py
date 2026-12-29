import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Rename the tables of the models moved to the `delta` app and use the new models.

    The old models are removed from the Django state only, the renamed tables are the ones
    used by the models added in `delta/migrations/0001_initial.py`.
    """

    dependencies = [
        ("core", "0121_detach_delta_from_apply_job"),
        ("delta", "0001_initial"),
    ]

    operations = [
        migrations.AlterModelTable(
            name="Delta",
            table="delta_delta",
        ),
        migrations.AlterModelTable(
            name="FaultyDeltaFile",
            table="delta_faultydeltafile",
        ),
        migrations.AlterField(
            model_name="applyjobdelta",
            name="delta",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                to="delta.delta",
            ),
        ),
        migrations.AlterField(
            model_name="applyjob",
            name="deltas_to_apply",
            field=models.ManyToManyField(
                through="core.ApplyJobDelta",
                to="delta.delta",
            ),
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.DeleteModel(name="Delta"),
                migrations.DeleteModel(name="FaultyDeltaFile"),
            ],
        ),
    ]
