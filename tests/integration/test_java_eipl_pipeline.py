"""EiPL and Prompt pipelines for a Java problem, with the dev mock LLM.

Runs ``execute_eipl_pipeline`` (the Celery task both types queue) eagerly. The
LLM is the dev mock (``USE_MOCK_OPENAI``), which answers a Java prompt with the
Java reference solution once per requested version. The sandbox is a fake that
grades on the host like the real service; the real sandbox run is in
``tests/sandbox/test_java_eipl_pipeline.py``.
"""

from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.test import override_settings

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.languages import JAVA
from purplex.problems_app.services import test_grading
from purplex.problems_app.services.mock_openai import _MockCompletions
from purplex.problems_app.services.segmentation_service import SegmentationService
from purplex.problems_app.tasks.pipeline import execute_eipl_pipeline
from purplex.submissions.models import CodeVariation, Submission, TestExecution
from tests.factories import (
    EiplProblemFactory,
    PromptProblemFactory,
    SubmissionFactory,
    TestCaseFactory,
    UserFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

PIPELINE = "purplex.problems_app.tasks.pipeline"

SIGNATURE = "def countAbove(nums: list[int], limit: int, inclusive: bool) -> int"
REFERENCE = (
    "public static int countAbove(int[] nums, int limit, boolean inclusive) {\n"
    "    int count = 0;\n"
    "    for (int n : nums) {\n"
    "        if (n > limit || (inclusive && n == limit)) {\n"
    "            count++;\n"
    "        }\n"
    "    }\n"
    "    return count;\n"
    "}\n"
)
COMPILE_ERROR = "Compilation failed:\nSolution.java:3: error: ';' expected"


def java_problem(factory, **kwargs):
    problem = factory(
        java=True,
        is_active=True,
        function_name="countAbove",
        function_signature=SIGNATURE,
        reference_solution=REFERENCE,
        **kwargs,
    )
    TestCaseFactory(
        problem=problem, inputs=[[1, 5, 7], 5, True], expected_output=2, order=0
    )
    TestCaseFactory(
        problem=problem,
        inputs=[[1, 2], 0, False],
        expected_output=2,
        is_hidden=True,
        order=1,
    )
    return problem


def fake_sandbox(failing_marker=None):
    """A sandbox that grades on the host like the real one.

    Every call returns the expected outputs (the reference is correct), except
    code containing ``failing_marker``, which fails to compile.
    """

    def test_solution(code, function_name, test_cases, **kwargs):
        if failing_marker and failing_marker in code:
            return test_grading.failed_run(
                test_cases, function_name, error=COMPILE_ERROR, row_error=COMPILE_ERROR
            )
        records = {
            i: {"value": test_case["expected_output"]}
            for i, test_case in enumerate(test_cases)
        }
        return test_grading.grade(test_cases, records, function_name, JAVA.format_value)

    service = MagicMock()
    service.test_solution.side_effect = test_solution
    return service


def run_pipeline(problem, service, problem_type):
    cache.clear()
    user = UserFactory()
    UserProfileFactory(user=user)
    submission = SubmissionFactory(
        user=user,
        problem=problem,
        submission_type=problem_type,
        raw_input="It counts the numbers above the limit.",
    )
    original_create = _MockCompletions.create
    with (
        override_settings(USE_MOCK_OPENAI=True, PRIVACY_ENABLE_AI_CONSENT_GATE=False),
        patch(f"{PIPELINE}.SharedDockerServiceContext") as context,
        patch(f"{PIPELINE}.publish_progress"),
        patch(f"{PIPELINE}.publish_completion"),
        patch.object(SegmentationService, "_log_segmentation_debug"),
        patch.object(SegmentationService, "_log_segmentation_result"),
        patch.object(
            _MockCompletions, "create", autospec=True, side_effect=original_create
        ) as llm,
    ):
        context.return_value.__enter__.return_value = service
        outcome = execute_eipl_pipeline.apply(
            args=[
                problem.id,
                submission.raw_input,
                user.id,
                submission.problem_set_id,
                None,
                str(submission.submission_id),
            ]
        )
    assert outcome.successful(), outcome.result
    system_prompts = [
        next(m["content"] for m in call.kwargs["messages"] if m["role"] == "system")
        for call in llm.call_args_list
    ]
    submission.refresh_from_db()
    return outcome.result, submission, system_prompts


def rows(result, index):
    return result["result"]["test_results"][index]["results"]


class TestJavaEiplPipeline:
    def test_all_versions_pass(self):
        problem = java_problem(EiplProblemFactory)
        service = fake_sandbox()

        result, submission, prompts = run_pipeline(problem, service, "eipl")

        # Five versions, each run as Java against the problem's signature.
        assert service.test_solution.call_count == 5
        for call in service.test_solution.call_args_list:
            assert call.kwargs["language"] == "java"
            assert call.kwargs["signature"] == SIGNATURE
            assert call.args[1] == "countAbove"
            assert "public static int countAbove(" in call.args[0]

        # The LLM was asked for Java with the exact signature.
        variation_prompt = prompts[0]
        assert "in Java based on the user's description" in variation_prompt
        assert (
            "public static int countAbove(int[] nums, int limit, boolean inclusive)"
            in variation_prompt
        )

        assert result["score"] == 100
        assert result["is_correct"] is True
        assert result["result"]["programming_language"] == "java"
        assert submission.programming_language == "java"
        variations = CodeVariation.objects.filter(submission=submission).order_by(
            "variation_index"
        )
        assert [v.generated_code for v in variations][0] == REFERENCE.strip()
        assert all(v.tests_passed == 2 for v in variations)

        # The calls are written in Java; the student gets the visible one.
        assert [row["function_call"] for row in rows(result, 0)] == [
            "countAbove({1, 5, 7}, 5, true)",
        ]
        assert result["result"]["test_results"][0]["hidden_tests"] == {
            "passed": 1,
            "total": 1,
        }
        staff = get_handler("eipl").serialize_result(submission, show_hidden=True)
        assert [
            row["function_call"] for row in staff["test_results"][0]["results"]
        ] == [
            "countAbove({1, 5, 7}, 5, true)",
            "countAbove({1, 2}, 0, false)",
        ]

    def test_segmentation_sees_the_java_reference(self):
        problem = java_problem(EiplProblemFactory)

        result, submission, prompts = run_pipeline(problem, fake_sandbox(), "eipl")

        assert problem.segmentation_enabled
        assert len(prompts) == 2
        segmentation_prompt = prompts[1]
        assert (
            "REFERENCE CODE (Java, lines numbered from 1):\n```java\n"
            + REFERENCE
            + "\n```"
        ) in segmentation_prompt
        segments = submission.segmentation.segments
        lines = sorted(line for segment in segments for line in segment["code_lines"])
        # The mock maps the student text onto every line of the Java code.
        assert lines == list(range(1, len(REFERENCE.strip().split("\n")) + 1))
        assert result["result"]["segmentation"] is not None

    def test_version_that_does_not_compile_is_a_failed_version(self):
        problem = java_problem(EiplProblemFactory)
        # The mock writes "// variation 3" above the third version.
        service = fake_sandbox(failing_marker="// variation 3")

        result, submission, prompts = run_pipeline(problem, service, "eipl")

        assert result["score"] == 80
        assert result["is_correct"] is False
        variations = list(
            CodeVariation.objects.filter(submission=submission).order_by(
                "variation_index"
            )
        )
        assert [v.tests_passed for v in variations] == [2, 2, 0, 2, 2]
        assert [v.tests_total for v in variations] == [2, 2, 2, 2, 2]
        errors = TestExecution.objects.filter(code_variation=variations[2])
        assert errors.count() == 2
        assert all(e.error_message == COMPILE_ERROR for e in errors)
        assert [row["error"] for row in rows(result, 2)] == [COMPILE_ERROR]
        assert result["result"]["test_results"][2]["hidden_tests"] == {
            "passed": 0,
            "total": 1,
        }
        # Correctness gate: no segmentation while a version fails.
        assert len(prompts) == 1


class TestJavaPromptPipeline:
    def test_function_table_problem(self):
        problem = java_problem(
            PromptProblemFactory,
            function_table_mode=True,
            display_data={
                "schema_version": 1,
                "calls": [{"args": [[1, 5, 7], 5, True], "return_value": 2}],
            },
        )
        service = fake_sandbox()

        result, submission, prompts = run_pipeline(problem, service, "prompt")

        assert result["problem_type"] == "prompt"
        assert result["score"] == 100
        assert result["result"]["programming_language"] == "java"
        assert submission.programming_language == "java"
        assert Submission.objects.get(pk=submission.pk).submission_type == "prompt"
        assert service.test_solution.call_count == 5
        assert {
            call.kwargs["language"] for call in service.test_solution.call_args_list
        } == {"java"}
        assert "```java\n" in prompts[0]
        assert rows(result, 0)[0]["function_call"] == "countAbove({1, 5, 7}, 5, true)"


class TestPythonUnchanged:
    def test_python_eipl_runs_as_python(self):
        problem = EiplProblemFactory(is_active=True)
        TestCaseFactory(problem=problem, inputs=[2], expected_output=4)

        def test_solution(code, function_name, test_cases, **kwargs):
            return test_grading.grade(test_cases, {0: {"value": 4}}, function_name)

        service = MagicMock()
        service.test_solution.side_effect = test_solution

        result, submission, prompts = run_pipeline(problem, service, "eipl")

        assert service.test_solution.call_args.kwargs["language"] == "python"
        assert prompts[0].startswith(
            "\nCreate five different implementations of a function called test_func "
            "based on the user's description."
        )
        assert result["result"]["programming_language"] == "python"
        assert rows(result, 0)[0]["function_call"] == "test_func(2)"
