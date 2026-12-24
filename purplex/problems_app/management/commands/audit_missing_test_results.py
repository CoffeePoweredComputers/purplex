"""
Count completed submissions that have no per-test results, per problem.

Read-only. Until issue #327 was fixed, every save in the problem editor deleted
the test results of all earlier submissions to the problem. They cannot be
restored; the scores and the number of tests passed were kept.

``lost`` counts the submissions that were graded on tests and have no results.
``never had any`` counts those whose code was refused before any test ran, or
whose problem had no tests. MCQ and Refute submissions have no tests and are not
counted.

Usage:
    python manage.py audit_missing_test_results
"""

from django.core.management.base import BaseCommand
from django.db.models import Count, Exists, OuterRef, Q

from purplex.submissions.models import CodeVariation, Submission, TestExecution


class Command(BaseCommand):
    help = "Count completed submissions without per-test results, per problem"

    def handle(self, *args, **options):
        of_submission = {"submission": OuterRef("pk")}
        problems = list(
            Submission.objects.filter(execution_status="completed")
            .exclude(submission_type__in=["mcq", "refute"])
            .annotate(
                has_results=Exists(TestExecution.objects.filter(**of_submission)),
                was_tested=Exists(
                    CodeVariation.objects.filter(tests_total__gt=0, **of_submission)
                ),
            )
            .values("problem__slug", "submission_type")
            .annotate(
                completed=Count("pk"),
                lost=Count("pk", filter=Q(has_results=False, was_tested=True)),
                never=Count("pk", filter=Q(has_results=False, was_tested=False)),
            )
            .order_by("problem__slug", "submission_type")
        )
        for row in problems:
            if row["lost"] or row["never"]:
                self.stdout.write(
                    f"{row['problem__slug']}  type={row['submission_type']}  "
                    f"completed={row['completed']}  lost={row['lost']}  "
                    f"never had any={row['never']}"
                )
        self.stdout.write(
            f"{sum(row['lost'] for row in problems)} of "
            f"{sum(row['completed'] for row in problems)} completed submissions "
            "lost their test results, in "
            f"{sum(row['lost'] > 0 for row in problems)} problems."
        )
