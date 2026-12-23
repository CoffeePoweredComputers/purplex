"""Move problems off the removed ``block`` probe mode.

``block`` never gave probes back. Its problems become ``explore`` (unlimited).
"""

from django.db import migrations


def block_to_explore(apps, schema_editor):
    for name in ("ProbeableCodeProblem", "ProbeableSpecProblem"):
        model = apps.get_model("problems_app", name)
        model.objects.filter(probe_mode="block").update(probe_mode="explore")


class Migration(migrations.Migration):
    dependencies = [
        ("problems_app", "0037_probe_modes_timed_refill"),
    ]

    operations = [
        # Reverse is a no-op: nothing records which problems were ``block``,
        # and ``explore`` is a valid mode in the previous release too.
        migrations.RunPython(block_to_explore, migrations.RunPython.noop),
    ]
