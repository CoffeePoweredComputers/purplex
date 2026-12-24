"""A C Debug-fix submission through the pipeline, in the real sandbox.

Runs ``execute_debug_fix_pipeline`` (the Celery task a student submission
queues) eagerly, with the shared Docker service replaced by a real pooled
service on the image built by ``python manage.py build_sandbox_image``. Marked
``docker_sandbox`` like the other tests here: skipped without Docker or the
image, and not part of the unit or integration selections.
"""

from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.cache import cache

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.services.docker_execution_service import (
    DockerExecutionService,
)
from purplex.problems_app.tasks.pipeline import execute_debug_fix_pipeline
from purplex.submissions.models import Submission
from tests.factories import (
    DebugFixProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    TestCaseFactory,
    UserFactory,
    UserProfileFactory,
)
from tests.sandbox.test_java_sandbox import PRODUCTION_LIMITS

pytestmark = [pytest.mark.docker_sandbox, pytest.mark.django_db]

PIPELINE_MODULE = "purplex.problems_app.tasks.pipeline"

CORRECT_FIX = "int add(int a, int b) {\n    return a + b;\n}\n"
WRONG_FIX = "int add(int a, int b) {\n    return a * b;\n}\n"
COMPILE_ERROR = "int add(int a, int b) {\n    return a + b\n}\n"
CRASH_ON_HIDDEN = (
    "int add(int a, int b) {\n"
    "    if (a < 0) {\n"
    "        int *nowhere = 0;\n"
    "        return *nowhere;\n"
    "    }\n"
    "    return a + b;\n"
    "}\n"
)


@pytest.fixture(scope="module")
def service():
    try:
        import docker

        client = docker.from_env()
        client.ping()
    except Exception as error:  # noqa: BLE001 - any failure means no Docker
        pytest.skip(f"Docker is not available: {error}")
    image = settings.CODE_EXECUTION["DOCKER_IMAGE"]
    try:
        client.images.get(image)
    except docker.errors.ImageNotFound:
        pytest.skip(f"Sandbox image {image} is missing (build_sandbox_image)")
    finally:
        client.close()

    with patch.dict(settings.CODE_EXECUTION, PRODUCTION_LIMITS):
        svc = DockerExecutionService()
    yield svc
    svc.close()


@pytest.fixture
def submit(service):
    """Submit code to a C Debug-fix problem with a visible and a hidden test."""
    cache.clear()
    problem = DebugFixProblemFactory(c=True, is_active=True)
    problem_set = ProblemSetFactory()
    ProblemSetMembershipFactory(problem_set=problem_set, problem=problem)
    TestCaseFactory(problem=problem, inputs=[2, 3], expected_output=5)
    TestCaseFactory(
        problem=problem, inputs=[-7, 40], expected_output=33, is_hidden=True
    )

    def run(code):
        user = UserFactory()
        UserProfileFactory(user=user)
        with (
            patch(
                "purplex.problems_app.services.docker_service_factory"
                ".get_shared_docker_service",
                return_value=service,
            ),
            patch(f"{PIPELINE_MODULE}.publish_progress"),
            patch(f"{PIPELINE_MODULE}.publish_completion"),
        ):
            outcome = execute_debug_fix_pipeline.apply(
                args=[problem.id, code, user.id, problem_set.id], throw=False
            )
        assert outcome.successful(), outcome.result
        submission = Submission.objects.get(user=user, problem=problem)
        return outcome.result, submission

    yield run
    cache.clear()


def rows(submission):
    """Every test's row, the hidden one included, as course staff get them."""
    result = get_handler("debug_fix").serialize_result(submission, show_hidden=True)
    (variation,) = result["test_results"]
    return variation["results"]


def student_view(result):
    """The rows' outcomes and the hidden tests' counts the student is sent."""
    (variation,) = result["result"]["test_results"]
    return [row["isSuccessful"] for row in variation["results"]], variation[
        "hidden_tests"
    ]


class TestCDebugFixPipeline:
    def test_correct_fix(self, submit):
        result, submission = submit(CORRECT_FIX)

        assert result["score"] == 100
        assert result["is_correct"] is True
        assert result["result"]["programming_language"] == "c"
        assert [row["isSuccessful"] for row in rows(submission)] == [True, True]
        assert [row["actual_output"] for row in rows(submission)] == [5, 33]
        assert student_view(result) == ([True], {"passed": 1, "total": 1})
        assert submission.programming_language == "c"
        assert submission.passed_all_tests is True

    def test_wrong_fix(self, submit):
        result, submission = submit(WRONG_FIX)

        assert result["score"] == 0
        assert result["is_correct"] is False
        assert [row["isSuccessful"] for row in rows(submission)] == [False, False]
        assert [row["actual_output"] for row in rows(submission)] == [6, -280]
        assert submission.passed_all_tests is False

    def test_compile_error_reaches_the_student(self, submit):
        result, submission = submit(COMPILE_ERROR)

        assert result["score"] == 0
        assert result["is_correct"] is False
        errors = [row["error"] for row in rows(submission)]
        assert len(errors) == 2
        for error in errors:
            # The compiler's message, at the line the student typed.
            assert error.startswith(
                "Compilation failed:\nsolution.c:2:17: error: expected"
            )
        assert submission.passed_all_tests is False

    def test_crash_in_the_hidden_test_costs_only_that_test(self, submit):
        result, submission = submit(CRASH_ON_HIDDEN)

        assert result["score"] == 50
        assert [row["isSuccessful"] for row in rows(submission)] == [True, False]
        assert rows(submission)[1]["error"] == "Crashed (SIGSEGV)"
        assert student_view(result) == ([True], {"passed": 0, "total": 1})
        assert "SIGSEGV" not in str(result)
        assert submission.passed_all_tests is False

    def test_misnamed_function_tells_the_student_why(self, submit):
        """A fix that renames the function is refused before it compiles.

        The reason has to reach the feedback rows: with none, the student saw
        "0 passing, 0 failing" and no explanation.
        """
        result, submission = submit(CORRECT_FIX.replace("add", "sum"))

        assert result["score"] == 0
        assert result["is_correct"] is False
        errors = [row["error"] for row in rows(submission)]
        assert errors == ["Code does not define the function add"] * 2
        assert submission.passed_all_tests is False
