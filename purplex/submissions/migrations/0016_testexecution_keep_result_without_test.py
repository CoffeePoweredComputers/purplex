"""Results outlive their test case and carry its hidden flag and description (#327).

Reversing makes ``test_case`` NOT NULL again, which PostgreSQL refuses once a
result's test was deleted: such results would have to be deleted by hand first.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("problems_app", "0031_remove_testcase_order_unique_together"),
        ("submissions", "0015_submission_probe_context"),
    ]

    operations = [
        migrations.AlterField(
            model_name="testexecution",
            name="test_case",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                to="problems_app.testcase",
            ),
        ),
        migrations.AddField(
            model_name="testexecution",
            name="is_hidden",
            field=models.BooleanField(
                blank=True,
                help_text="The test was hidden from students when it ran, or when it was deleted. Null: not recorded. Read hidden_from_students instead",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="testexecution",
            name="test_description",
            field=models.CharField(
                blank=True,
                db_default="",
                default="",
                help_text="The test's description when it ran",
                max_length=200,
            ),
        ),
    ]
