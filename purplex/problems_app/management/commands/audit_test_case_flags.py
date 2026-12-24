"""
List the problems whose test cases carry no hidden and no sample flag.

Read-only. Until issue #322 was fixed, every save in the problem editor cleared
``is_hidden`` and ``is_sample`` on all test cases of the problem. A problem
listed here may have lost its flags that way, or may never have had any: the
flags that were lost are not recorded anywhere. ``version`` goes up by one with
every save through the editor's API, so a problem still at version 1 has not
been saved since it was created and lost nothing.

Usage:
    python manage.py audit_test_case_flags
"""

from django.core.management.base import BaseCommand
from django.db.models import Count, Q

from purplex.problems_app.models import Problem


class Command(BaseCommand):
    help = "List problems whose test cases have no hidden and no sample flags"

    def handle(self, *args, **options):
        with_tests = Problem.objects.annotate(
            tests=Count("test_cases"),
            flagged=Count(
                "test_cases",
                filter=Q(test_cases__is_hidden=True) | Q(test_cases__is_sample=True),
            ),
        ).filter(tests__gt=0)
        unflagged = list(with_tests.filter(flagged=0).order_by("slug"))

        for problem in unflagged:
            self.stdout.write(
                f"{problem.slug}  type={problem.problem_type}  "
                f"language={problem.programming_language}  tests={problem.tests}  "
                f"version={problem.version}  "
                f"updated={problem.updated_at:%Y-%m-%d}"
            )
        edited = sum(problem.version > 1 for problem in unflagged)
        self.stdout.write(
            f"{len(unflagged)} of {with_tests.count()} problems with test cases "
            f"have no hidden and no sample test; {edited} of them were saved "
            "after they were created."
        )
