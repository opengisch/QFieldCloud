from django.db import migrations


def create_protected_tags(apps, schema_editor):
    """Create the protected public tags.

    The names are written out, not taken from `ProtectedTagName`, so this
    migration always creates the same tags, even if the enum changes later.
    """
    tag_model = apps.get_model("project", "Tag")

    tag_model.objects.get_or_create(owner=None, name="Archived")


class Migration(migrations.Migration):
    dependencies = [
        ("project", "0021_tag_project_tags_tag_project_tag_owner_name_uniq_and_more"),
    ]

    operations = [
        # Rolling back keeps the tags, so projects don't lose them.
        migrations.RunPython(create_protected_tags, migrations.RunPython.noop),
    ]
