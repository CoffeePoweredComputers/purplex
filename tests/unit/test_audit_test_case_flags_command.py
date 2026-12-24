"""Tests for the audit_test_case_flags management command."""

from io import StringIO

import pytest
from django.core.management import call_command

from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    McqProblemFactory,
    TestCaseFactory,
)

pytestmark = [pytest.mark.unit, pytest.mark.django_db]


def run_audit() -> list[str]:
    out = StringIO()
    call_command("audit_test_case_flags", stdout=out)
    return out.getvalue().splitlines()


def test_lists_only_problems_whose_tests_have_no_flag():
    unflagged = DebugFixProblemFactory(java=True, slug="lost", version=3)
    TestCaseFactory.create_batch(2, problem=unflagged)
    never_saved = EiplProblemFactory(slug="untouched")
    TestCaseFactory(problem=never_saved)
    hidden = EiplProblemFactory(slug="with-hidden")
    TestCaseFactory(problem=hidden)
    TestCaseFactory(problem=hidden, is_hidden=True)
    sample = EiplProblemFactory(slug="with-sample")
    TestCaseFactory(problem=sample, is_sample=True)
    EiplProblemFactory(slug="without-tests")
    McqProblemFactory(slug="mcq")

    lines = run_audit()

    assert len(lines) == 3
    assert lines[0].startswith(
        "lost  type=debug_fix  language=java  tests=2  version=3  updated="
    )
    assert lines[1].startswith(
        "untouched  type=eipl  language=python  tests=1  version=1  updated="
    )
    assert lines[2] == (
        "2 of 4 problems with test cases have no hidden and no sample test; "
        "1 of them were saved after they were created."
    )


def test_changes_nothing():
    problem = EiplProblemFactory()
    test_case = TestCaseFactory(problem=problem)
    updated_at = problem.updated_at

    run_audit()

    problem.refresh_from_db()
    test_case.refresh_from_db()
    assert problem.updated_at == updated_at
    assert (test_case.is_hidden, test_case.is_sample) == (False, False)
