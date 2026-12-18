"""Integration tests for Java Debug-fix problems through the API and pipeline.

The sandbox is mocked here; tests/sandbox/test_java_debug_fix_pipeline.py
runs the same paths against the real image.
"""

from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache

from purplex.problems_app.tasks.pipeline import (
    execute_debug_fix_pipeline,
    execute_probeable_code_pipeline,
    run_code_submission,
)
from tests.factories import (
    DebugFixProblemFactory,
    ProbeableCodeProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    TestCaseFactory,
    UserFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

PIPELINE_MODULE = "purplex.problems_app.tasks.pipeline"
TEST_URL = "/api/admin/test-problem/"
SIG = "def add(a: int, b: int) -> int"
REFERENCE = "public static int add(int a, int b) {\n    return a + b;\n}\n"
BUGGY = "public static int add(int a, int b) {\n    return a - b;\n}\n"


@pytest.fixture
def java_enabled(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java"]


@pytest.fixture
def sandbox():
    """Mocked shared Docker service, for both the views and the pipeline."""
    service = MagicMock()
    service.test_solution.return_value = {
        "testsPassed": 1,
        "totalTests": 1,
        "success": True,
        "results": [],
    }
    with (
        patch(
            "purplex.problems_app.views.admin_views.SharedDockerServiceContext"
        ) as views_ctx,
        patch(f"{PIPELINE_MODULE}.SharedDockerServiceContext") as pipeline_ctx,
    ):
        views_ctx.return_value.__enter__.return_value = service
        pipeline_ctx.return_value.__enter__.return_value = service
        yield service


def problem_payload(**overrides):
    payload = {
        "problem_type": "debug_fix",
        "title": "Add in Java",
        "programming_language": "java",
        "function_signature": SIG,
        "reference_solution": REFERENCE,
        "buggy_code": BUGGY,
        "test_cases": [{"inputs": [1, 2], "expected_output": 3}],
    }
    payload.update(overrides)
    return payload


class TestCreateJavaDebugFix:
    def test_rejected_while_java_is_disabled(self, admin_client):
        response = admin_client.post(
            "/api/admin/problems/", problem_payload(), format="json"
        )
        assert response.status_code == 400
        assert response.data["programming_language"] == [
            "Java is not enabled on this server"
        ]

    def test_created_when_enabled(self, admin_client, java_enabled):
        response = admin_client.post(
            "/api/admin/problems/", problem_payload(), format="json"
        )
        assert response.status_code == 201, response.data
        assert response.data["programming_language"] == "java"
        assert response.data["function_name"] == "add"
        assert response.data["buggy_code"] == BUGGY.strip()

    def test_instructor_create_rejects_bad_test_values(
        self, instructor_client, java_enabled
    ):
        response = instructor_client.post(
            "/api/instructor/problems/",
            problem_payload(test_cases=[{"inputs": [1, 2], "expected_output": 3.5}]),
            format="json",
        )
        assert response.status_code == 400
        assert response.data["test_cases"] == [
            "Test 1, expected output: expected an int, got float 3.5"
        ]

    @pytest.mark.parametrize("problem_type", ["probeable_code", "refute"])
    def test_python_only_types_reject_java(
        self, admin_client, java_enabled, problem_type
    ):
        response = admin_client.post(
            "/api/admin/problems/",
            problem_payload(problem_type=problem_type),
            format="json",
        )
        assert response.status_code == 400
        assert "not supported" in str(response.data["programming_language"])


class TestSingleTestCaseEndpoints:
    def test_add_checks_java_types(self, admin_client):
        problem = DebugFixProblemFactory(java=True)
        url = f"/api/admin/problems/{problem.slug}/test-cases/"

        bad = admin_client.post(
            url, {"inputs": [1, "2"], "expected_output": 3}, format="json"
        )
        good = admin_client.post(
            url, {"inputs": [1, 2], "expected_output": 3}, format="json"
        )

        assert bad.status_code == 400
        assert bad.data["test_cases"] == [
            "Test 1, parameter b: expected an int, got str '2'"
        ]
        assert good.status_code == 201, good.data

    def test_update_checks_merged_values(self, admin_client):
        problem = DebugFixProblemFactory(java=True)
        test_case = TestCaseFactory(problem=problem, inputs=[1, 2], expected_output=3)
        url = f"/api/admin/problems/{problem.slug}/test-cases/{test_case.id}/"

        response = admin_client.put(url, {"expected_output": [3]}, format="json")

        assert response.status_code == 400
        assert "expected output: expected an int" in response.data["test_cases"][0]
        test_case.refresh_from_db()
        assert test_case.expected_output == 3

    def test_python_problem_unchanged(self, admin_client):
        problem = DebugFixProblemFactory()
        url = f"/api/admin/problems/{problem.slug}/test-cases/"
        response = admin_client.post(
            url, {"inputs": ["anything"], "expected_output": {"k": 1}}, format="json"
        )
        assert response.status_code == 201, response.data


class TestReferenceSolutionRun:
    def test_python_call_unchanged(self, admin_client, sandbox):
        response = admin_client.post(
            TEST_URL,
            {
                "function_name": "add",
                "reference_solution": "def add(a, b):\n    return a + b",
                "test_cases": [{"inputs": [1, 2], "expected_output": 3}],
            },
            format="json",
        )
        assert response.status_code == 200, response.data
        kwargs = sandbox.test_solution.call_args.kwargs
        assert kwargs["language"] == "python"
        assert kwargs["signature"] is None
        assert response.data["programming_language"] == "python"

    def test_java_routed_with_signature(self, admin_client, sandbox, java_enabled):
        response = admin_client.post(
            TEST_URL,
            {
                "function_name": "add",
                "function_signature": SIG,
                "programming_language": "java",
                "reference_solution": REFERENCE,
                "test_cases": [{"inputs": [1, 2], "expected_output": 3}],
            },
            format="json",
        )
        assert response.status_code == 200, response.data
        args = sandbox.test_solution.call_args
        assert args.args[0] == REFERENCE
        assert args.kwargs["language"] == "java"
        assert args.kwargs["signature"] == SIG
        assert response.data["programming_language"] == "java"

    def test_instructor_endpoint_routes_too(
        self, instructor_client, sandbox, java_enabled
    ):
        response = instructor_client.post(
            "/api/instructor/test-problem/",
            {
                "function_name": "add",
                "function_signature": SIG,
                "programming_language": "java",
                "reference_solution": REFERENCE,
                "test_cases": [{"inputs": [1, 2], "expected_output": 3}],
            },
            format="json",
        )
        assert response.status_code == 200, response.data
        assert sandbox.test_solution.call_args.kwargs["language"] == "java"

    @pytest.mark.parametrize(
        ("extra", "message"),
        [
            ({"programming_language": "cobol"}, "Unknown programming language"),
            (
                {"programming_language": "java", "function_signature": SIG},
                "Java is not enabled on this server",
            ),
        ],
    )
    def test_rejected_before_running(self, admin_client, sandbox, extra, message):
        payload = {
            "function_name": "add",
            "reference_solution": REFERENCE,
            "test_cases": [{"inputs": [1, 2], "expected_output": 3}],
            **extra,
        }
        response = admin_client.post(TEST_URL, payload, format="json")
        assert response.status_code == 400
        assert message in response.data["error"]
        sandbox.test_solution.assert_not_called()

    def test_java_needs_a_signature(self, admin_client, sandbox, java_enabled):
        response = admin_client.post(
            TEST_URL,
            {
                "function_name": "add",
                "programming_language": "java",
                "reference_solution": REFERENCE,
                "test_cases": [{"inputs": [1, 2], "expected_output": 3}],
            },
            format="json",
        )
        assert response.status_code == 400
        assert response.data["error"] == (
            "function_signature is required to test Java code"
        )
        sandbox.test_solution.assert_not_called()


def submit(task, problem, code):
    """Run a pipeline task eagerly for a new student; return the outcome."""
    cache.clear()
    problem_set = ProblemSetFactory()
    ProblemSetMembershipFactory(problem_set=problem_set, problem=problem)
    TestCaseFactory(problem=problem, inputs=[1, 2], expected_output=3)
    user = UserFactory()
    UserProfileFactory(user=user)
    with (
        patch(f"{PIPELINE_MODULE}.publish_progress"),
        patch(f"{PIPELINE_MODULE}.publish_completion"),
    ):
        outcome = task.apply(
            args=[problem.id, code, user.id, problem_set.id], throw=False
        )
    assert outcome.successful(), outcome.result
    return outcome


class TestPipelineRouting:
    def test_run_code_submission_defaults_to_python(self, sandbox):
        run_code_submission("code", "f", [{"inputs": [], "expected_output": 1}], 7)
        kwargs = sandbox.test_solution.call_args.kwargs
        assert kwargs["language"] == "python"
        assert kwargs["signature"] is None

    @pytest.mark.parametrize(
        ("factory_kwargs", "language"),
        [({"java": True}, "java"), ({}, "python")],
        ids=["java", "python"],
    )
    def test_debug_fix_pipeline_passes_problem_language(
        self, sandbox, factory_kwargs, language
    ):
        problem = DebugFixProblemFactory(is_active=True, **factory_kwargs)
        outcome = submit(
            execute_debug_fix_pipeline, problem, problem.reference_solution
        )
        args = sandbox.test_solution.call_args
        assert args.args[0] == problem.reference_solution
        assert args.kwargs["language"] == language
        assert args.kwargs["signature"] == problem.function_signature
        assert outcome.result["result"]["programming_language"] == language

    def test_probeable_code_pipeline_passes_python(self, sandbox):
        problem = ProbeableCodeProblemFactory(is_active=True)
        submit(
            execute_probeable_code_pipeline,
            problem,
            "def f(a, b):\n    return a + b",
        )
        assert sandbox.test_solution.call_args.kwargs["language"] == "python"
