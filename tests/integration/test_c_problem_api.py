"""Integration tests for C problems through the authoring API and pipeline.

The sandbox is mocked here; tests/sandbox/test_c_debug_fix_pipeline.py and
test_c_eipl_pipeline.py run the same paths against the real image.
"""

from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache

from purplex.problems_app.tasks.pipeline import execute_debug_fix_pipeline
from tests.factories import (
    DebugFixProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    TestCaseFactory,
    UserFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

PIPELINE_MODULE = "purplex.problems_app.tasks.pipeline"
SIG = "def add(a: int, b: int) -> int"
REFERENCE = "int add(int a, int b) {\n    return a + b;\n}\n"
BUGGY = "int add(int a, int b) {\n    return a - b;\n}\n"


@pytest.fixture
def c_enabled(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]


def problem_payload(**overrides):
    payload = {
        "problem_type": "debug_fix",
        "title": "Add in C",
        "programming_language": "c",
        "function_signature": SIG,
        "reference_solution": REFERENCE,
        "buggy_code": BUGGY,
        "test_cases": [{"inputs": [1, 2], "expected_output": 3}],
    }
    payload.update(overrides)
    return payload


class TestCreateCProblems:
    def test_rejected_while_c_is_disabled(self, admin_client):
        response = admin_client.post(
            "/api/admin/problems/", problem_payload(), format="json"
        )
        assert response.status_code == 400
        assert response.data["programming_language"] == [
            "C is not enabled on this server"
        ]

    def test_created_when_enabled(self, admin_client, c_enabled):
        response = admin_client.post(
            "/api/admin/problems/", problem_payload(), format="json"
        )
        assert response.status_code == 201, response.data
        assert response.data["programming_language"] == "c"
        assert response.data["function_name"] == "add"

    def test_string_array_return_is_refused(self, admin_client, c_enabled):
        response = admin_client.post(
            "/api/admin/problems/",
            problem_payload(
                function_signature="def add(a: int, b: int) -> list[str]",
                test_cases=[{"inputs": [1, 2], "expected_output": ["3"]}],
            ),
            format="json",
        )
        assert response.status_code == 400
        assert "cannot return a list of strings" in str(
            response.data["function_signature"]
        )

    def test_nul_in_a_string_input_is_refused(self, instructor_client, c_enabled):
        response = instructor_client.post(
            "/api/instructor/problems/",
            problem_payload(
                function_signature="def add(a: str, b: int) -> int",
                reference_solution=(
                    "int add(const char* a, int b) {\n    return b;\n}\n"
                ),
                buggy_code="int add(const char* a, int b) {\n    return 0;\n}\n",
                test_cases=[{"inputs": ["x\u0000y", 2], "expected_output": 2}],
            ),
            format="json",
        )
        assert response.status_code == 400
        assert response.data["test_cases"] == [
            "Test 1, parameter a: a C string cannot contain the NUL character"
        ]

    @pytest.mark.parametrize("problem_type", ["mcq"])
    def test_python_only_types_reject_c(self, admin_client, c_enabled, problem_type):
        response = admin_client.post(
            "/api/admin/problems/",
            problem_payload(problem_type=problem_type),
            format="json",
        )
        assert response.status_code == 400
        assert "not supported" in str(response.data["programming_language"])

    def test_metadata_lists_c_for_the_code_types(self, admin_client, c_enabled):
        data = admin_client.get("/api/programming-languages/").data
        c_entry = next(lang for lang in data["languages"] if lang["key"] == "c")
        assert c_entry["ace_mode"] == "c_cpp"
        assert c_entry["features"]["suggested_trace"] is False
        supported = {
            problem_type
            for problem_type, keys in data["problem_types"].items()
            if "c" in keys
        }
        assert supported == {
            "debug_fix",
            "eipl",
            "prompt",
            "probeable_code",
            "probeable_spec",
            "refute",
        }


class TestCDebugFixPipeline:
    def test_language_and_signature_reach_the_sandbox(self):
        cache.clear()
        problem = DebugFixProblemFactory(c=True, is_active=True)
        problem_set = ProblemSetFactory()
        ProblemSetMembershipFactory(problem_set=problem_set, problem=problem)
        TestCaseFactory(problem=problem, inputs=[2, 3], expected_output=5)
        user = UserFactory()
        UserProfileFactory(user=user)
        service = MagicMock()
        service.test_solution.return_value = {
            "testsPassed": 1,
            "totalTests": 1,
            "success": True,
            "results": [
                {
                    "isSuccessful": True,
                    "function_call": "add(2, 3)",
                    "expected_output": 5,
                    "actual_output": 5,
                    "error": None,
                }
            ],
        }
        with (
            patch(f"{PIPELINE_MODULE}.SharedDockerServiceContext") as context,
            patch(f"{PIPELINE_MODULE}.publish_progress"),
            patch(f"{PIPELINE_MODULE}.publish_completion"),
        ):
            context.return_value.__enter__.return_value = service
            outcome = execute_debug_fix_pipeline.apply(
                args=[problem.id, REFERENCE, user.id, problem_set.id], throw=False
            )
        cache.clear()
        assert outcome.successful(), outcome.result
        kwargs = service.test_solution.call_args.kwargs
        assert kwargs["language"] == "c"
        assert kwargs["signature"] == problem.function_signature
        assert outcome.result["result"]["programming_language"] == "c"
