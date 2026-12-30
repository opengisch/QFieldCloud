from django.db import migrations, models


class Migration(migrations.Migration):
    """Drop the `created_at` indexes of `Job` and `Delta`, the `(created_at, created_by)` indexes cover them."""

    dependencies = [
        ("core", "0117_active_users_indexes"),
    ]

    operations = [
        migrations.AlterField(
            model_name="job",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True),
        ),
        migrations.AlterField(
            model_name="delta",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True),
        ),
    ]
