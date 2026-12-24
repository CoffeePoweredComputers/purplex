"""Tests for the audit_missing_test_results management command."""

from io import StringIO

import pytest
from django.core.management import call_command

from tests.factories import (
    CodeVariationFactory,
    DebugFixProblemFactory,
    EiplProblemFactory,
    McqProblemFactory,
    SubmissionFactory,
    TestExecutionFactory,
)

pytestmark = [pytest.mark.unit, pytest.mark.django_db]


def run_audit() -> list[str]:
    out = StringIO()
    call_command("audit_missing_test_results", stdout=out)
    return out.getvalue().splitlines()


def submission(problem, *, tests_total, results=0, status="completed"):
    made = SubmissionFactory(
        problem=problem,
        submission_type=problem.problem_type,
        execution_status=status,
    )
    version = CodeVariationFactory(submission=made, tests_total=tests_total)
    TestExecutionFactory.create_batch(results, submission=made, code_variation=version)
    return made


def test_counts_submissions_without_results():
    edited = DebugFixProblemFactory(slug="edited")
    submission(edited, tests_total=2)
    submission(edited, tests_total=2)
    submission(edited, tests_total=2, results=2)
    submission(edited, tests_total=0)
    submission(edited, tests_total=2, status="failed")
    submission(EiplProblemFactory(slug="intact"), tests_total=1, results=1)
    mcq = McqProblemFactory(slug="mcq")
    SubmissionFactory(problem=mcq, submission_type="mcq", execution_status="completed")

    assert run_audit() == [
        "edited  type=debug_fix  completed=4  lost=2  never had any=1",
        "2 of 5 completed submissions lost their test results, in 1 problems.",
    ]


def test_without_submissions():
    assert run_audit() == [
        "0 of 0 completed submissions lost their test results, in 0 problems."
    ]
