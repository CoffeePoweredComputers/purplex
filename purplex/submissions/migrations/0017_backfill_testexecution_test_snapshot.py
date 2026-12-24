"""Copy each test's hidden flag and description onto its past results (#327).

What the test was when it ran is not known, so its current state is copied. In
batches, each its own transaction; only rows without a recorded flag are
touched, so it can be stopped and run again.
"""

from django.db import migrations
from django.db.models import Max, OuterRef, Subquery

BATCH = 10_000


def copy_from_tests(apps, schema_editor):
    db = schema_editor.connection.alias
    TestExecution = apps.get_model("submissions", "TestExecution")
    TestCase = apps.get_model("problems_app", "TestCase")
    test = TestCase.objects.using(db).filter(pk=OuterRef("test_case_id"))
    rows = TestExecution.objects.using(db).filter(
        is_hidden__isnull=True, test_case__isnull=False
    )
    last = rows.aggregate(last=Max("pk"))["last"] or 0
    for start in range(0, last, BATCH):
        rows.filter(pk__gt=start, pk__lte=start + BATCH).update(
            is_hidden=Subquery(test.values("is_hidden")),
            test_description=Subquery(test.values("description")),
        )


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("submissions", "0016_testexecution_keep_result_without_test"),
    ]

    operations = [
        migrations.RunPython(copy_from_tests, migrations.RunPython.noop),
    ]
