"""Unit tests for ``Submission.programming_language``.

The language is copied from the problem when the submission is created, and
appears in the review payloads and the research export.
"""

import dataclasses

import pytest

from purplex.problems_app.languages import PYTHON, base
from purplex.problems_app.services.research_export_service import (
    ResearchExportService,
)
from purplex.submissions.services import SubmissionService
from tests.factories import (
    DebugFixProblemFactory,
    McqProblemFactory,
    ProblemSetFactory,
    SubmissionFactory,
    UserFactory,
)

pytestmark = [pytest.mark.unit, pytest.mark.django_db]

FAKE_JAVA = dataclasses.replace(PYTHON, key="java", label="Java")


@pytest.fixture
def java_registered(monkeypatch):
    monkeypatch.setitem(base._REGISTRY, "java", FAKE_JAVA)


def _create(problem):
    return SubmissionService.create_submission(
        user=UserFactory(),
        problem=problem,
        raw_input="b",
        submission_type=problem.problem_type,
        problem_set=ProblemSetFactory(),
    )


class TestCreation:
    def test_defaults_to_python(self):
        submission = _create(McqProblemFactory())
        submission.refresh_from_db()

        assert submission.programming_language == "python"

    def test_copied_from_problem(self, java_registered):
        submission = _create(McqProblemFactory(programming_language="java"))
        submission.refresh_from_db()

        assert submission.programming_language == "java"

    def test_not_rewritten_when_problem_changes(self, java_registered):
        problem = McqProblemFactory()
        submission = _create(problem)
        problem.programming_language = "java"
        problem.save()
        submission.refresh_from_db()

        assert submission.programming_language == "python"


class TestPayloads:
    def test_submission_details(self, java_registered):
        submission = SubmissionFactory(
            problem=McqProblemFactory(programming_language="java"),
            submission_type="mcq",
        )

        details = SubmissionService.get_submission_details(submission.submission_id)

        assert details["programming_language"] == "java"

    def test_submission_details_name_the_function(self):
        problem = DebugFixProblemFactory(java=True)
        submission = SubmissionFactory(problem=problem, submission_type="debug_fix")

        details = SubmissionService.get_submission_details(submission.submission_id)

        assert details["problem"]["function_name"] == problem.function_name

    def test_research_export(self, java_registered):
        SubmissionFactory(
            problem=McqProblemFactory(programming_language="java"),
            submission_type="mcq",
            user__research_consent=True,
        )
        SubmissionFactory(
            problem=McqProblemFactory(),
            submission_type="mcq",
            user__research_consent=True,
        )

        rows = ResearchExportService.export_complete_dataset()["submissions"]

        assert sorted(r["programming_language"] for r in rows) == ["java", "python"]
