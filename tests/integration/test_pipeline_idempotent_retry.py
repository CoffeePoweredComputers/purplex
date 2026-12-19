"""A pipeline task run twice with the same task id returns the stored result.

With ``task_acks_late`` a task whose worker died is delivered again with the
same id. Each pipeline then finds the Submission that carries that
``celery_task_id`` and rebuilds the result from it instead of grading again.
For EiPL, Prompt and Probeable Spec that rebuild used the base ``Problem``
instead of the problem's own class and crashed with AttributeError
(``get_segmentation_threshold``, ``function_name``).

Each test drives the real task twice (eager ``apply``), with the LLM and the
sandbox mocked, and checks the second run returns the first run's result
without storing anything new.
"""

from unittest.mock import MagicMock, patch

import pytest

from purplex.problems_app.tasks.pipeline import (
    execute_debug_fix_pipeline,
    execute_eipl_pipeline,
    execute_probeable_code_pipeline,
)
from purplex.submissions.models import SegmentationAnalysis, Submission
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    PromptProblemFactory,
    TestCaseFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

PIPELINE = "purplex.problems_app.tasks.pipeline"

SEGMENTATION = {
    "success": True,
    "segment_count": 1,
    "comprehension_level": "relational",
    "segments": [{"id": 1, "text": "doubles the number", "code_lines": [2]}],
    "code_mappings": {"1": [2]},
    "confidence": 0.9,
    "feedback": "Clear, high-level description.",
    "improvements": [],
}

# problem type: (factory, factory kwargs, task, student input, generated code,
#                test inputs, expected output, segmented)
CASES = {
    "eipl": (
        EiplProblemFactory,
        {},
        execute_eipl_pipeline,
        "Returns double the number",
        "def test_func(x):\n    return x * 2",
        [2],
        4,
        True,
    ),
    "prompt": (
        PromptProblemFactory,
        {},
        execute_eipl_pipeline,
        "Returns the word result",
        'def analyze():\n    return "result"',
        [],
        "result",
        False,
    ),
    "probeable_spec": (
        ProbeableSpecProblemFactory,
        {},
        execute_eipl_pipeline,
        "Returns the square of the number",
        "def discover(x):\n    return x ** 2",
        [3],
        9,
        True,
    ),
    "debug_fix": (
        DebugFixProblemFactory,
        {"function_name": "add_numbers"},
        execute_debug_fix_pipeline,
        "def add_numbers(a, b):\n    return a + b",
        None,
        [1, 2],
        3,
        False,
    ),
    "probeable_code": (
        ProbeableCodeProblemFactory,
        {"function_name": "mystery"},
        execute_probeable_code_pipeline,
        "def mystery(x):\n    return x * 2",
        None,
        [2],
        4,
        False,
    ),
}


def _run(task, args, task_id, generated_code, test_case):
    """Run the task eagerly with a mocked LLM and sandbox; return its result."""
    sandbox = MagicMock()
    sandbox.test_solution.return_value = {
        "testsPassed": 1,
        "totalTests": 1,
        "success": True,
        "results": [
            {
                "pass": True,
                "inputs": test_case.inputs,
                "expected_output": test_case.expected_output,
                "actual_output": test_case.expected_output,
            }
        ],
    }
    segmentation_service = MagicMock()
    segmentation_service.return_value.segment_prompt.side_effect = lambda **_: dict(
        SEGMENTATION
    )
    with (
        patch(
            f"{PIPELINE}.generate_variations_helper",
            return_value=[generated_code],
        ),
        patch(f"{PIPELINE}.SegmentationService", segmentation_service),
        patch(f"{PIPELINE}.SharedDockerServiceContext") as docker_context,
        patch(f"{PIPELINE}.publish_progress"),
        patch(f"{PIPELINE}.publish_completion"),
        patch("purplex.submissions.services.ProgressService.process_submission"),
    ):
        docker_context.return_value.__enter__.return_value = sandbox
        async_result = task.apply(args=args, task_id=task_id)
    if async_result.failed():
        raise async_result.result
    return async_result.result


@pytest.mark.parametrize("problem_type", list(CASES))
def test_second_run_returns_the_stored_result(ai_consented_user, problem_type):
    (
        factory_cls,
        factory_kwargs,
        task,
        student_input,
        generated_code,
        inputs,
        expected,
        segmented,
    ) = CASES[problem_type]
    problem = factory_cls(is_active=True, **factory_kwargs)
    problem_set = ProblemSetFactory()
    ProblemSetMembershipFactory(problem_set=problem_set, problem=problem)
    test_case = TestCaseFactory(
        problem=problem, inputs=inputs, expected_output=expected
    )
    args = [problem.id, student_input, ai_consented_user.id, problem_set.id]
    task_id = f"task-idempotent-{problem_type}"

    first = _run(task, args, task_id, generated_code, test_case)
    second = _run(task, args, task_id, generated_code, test_case)

    submissions = Submission.objects.filter(problem=problem)
    assert submissions.count() == 1
    submission = submissions.get()
    assert submission.celery_task_id == task_id
    assert first["submission_id"] == str(submission.submission_id)
    assert first["score"] == 100
    assert first["is_correct"] is True

    assert second["submission_id"] == first["submission_id"]
    assert second["score"] == first["score"]
    assert second["is_correct"] is first["is_correct"]
    assert second["completion_status"] == first["completion_status"]
    assert second["result"] == first["result"]
    if problem_type in ("debug_fix", "probeable_code"):
        assert second["idempotent_hit"] is True
    else:
        assert second["problem_type"] == problem_type
        assert second["problem_slug"] == problem.slug

    assert (
        SegmentationAnalysis.objects.filter(submission=submission).exists() is segmented
    )
    if segmented:
        assert first["segmentation"]["segment_count"] == 1
        assert second["segmentation"]["segment_count"] == 1
        assert second["segmentation"]["passed"] is True
        assert (
            second["segmentation"]["threshold"] == (first["segmentation"]["threshold"])
        )
