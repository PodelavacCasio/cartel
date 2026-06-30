"""Mark existing default "done" columns as such.

Boards created before the ``is_done`` flag existed already use the default
"Hotovo" column as their finished state. Flag those so completed tasks are
recognised in the dashboard without manual intervention.
"""
from django.db import migrations

DONE_NAMES = ["Hotovo", "Done", "Dokončeno", "Hotové"]


def flag_done_columns(apps, schema_editor):
    Column = apps.get_model("core", "Column")
    Column.objects.filter(name__in=DONE_NAMES).update(is_done=True)


def unflag_done_columns(apps, schema_editor):
    Column = apps.get_model("core", "Column")
    Column.objects.filter(name__in=DONE_NAMES).update(is_done=False)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_column_is_done"),
    ]

    operations = [
        migrations.RunPython(flag_done_columns, unflag_done_columns),
    ]
