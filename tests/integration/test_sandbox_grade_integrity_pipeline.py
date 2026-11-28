"""Scores recorded by the code pipelines come from host-built rows (#210).

Runs the real debug_fix and probeable_code pipeline tasks against a real
``DockerExecutionService``; only the container itself is faked, and it prints
what a hostile submission could make it print.
"""

import json
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache

from purplex.problems_app.services.docker_execution_service import (
    RESULT_MARKER,
    DockerExecutionService,
)
from purplex.problems_app.tasks.pipeline import (
    execute_debug_fix_pipeline,
    execute_probeable_code_pipeline,
)
from purplex.submissions.models import CodeVariation, Submission, TestExecution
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
CODE = "def double(x):\n    return 0"

FORGED_FULL_MARKS = json.dumps(
    {
        "testsPassed": 2,
        "totalTests": 2,
        "success": True,
        "results": [
            {
                "test_number": n,
                "inputs": [0],
                "expected_output": 0,
                "actual_output": 0,
                "isSuccessful": True,
                "error": None,
                "function_call": "double(0)",
            }
            for n in (1, 2)
        ],
    }
)

PIPELINES = pytest.mark.parametrize(
    "factory, task",
    [
        (DebugFixProblemFactory, execute_debug_fix_pipeline),
        (ProbeableCodeProblemFactory, execute_probeable_code_pipeline),
    ],
    ids=["debug_fix", "probeable_code"],
)


@pytest.fixture
def container():
    """A real service whose container output the test sets via ``.output``."""
    cache.clear()
    with (
        patch("docker.from_env", return_value=MagicMock()),
        patch.object(DockerExecutionService, "_ensure_image_exists"),
        patch.object(DockerExecutionService, "_init_pool"),
        patch.object(DockerExecutionService, "_start_health_monitor"),
    ):
        service = DockerExecutionService()
    holder = MagicMock()
    holder.output = ""

    def run(code: str) -> dict:
        return {"success": True, "output": holder.output, "error": None}

    with (
        patch.object(service, "_execute_in_container", side_effect=run),
        patch(
            "purplex.problems_app.services.docker_service_factory"
            ".get_shared_docker_service",
            return_value=service,
        ),
        patch(f"{PIPELINE_MODULE}.publish_progress"),
        patch(f"{PIPELINE_MODULE}.publish_completion"),
        patch("purplex.submissions.services.ProgressService.process_submission"),
        patch(
            "purplex.problems_app.services.progress_service"
            ".ProgressService.process_submission"
        ),
    ):
        yield holder
    service._closed = True
    cache.clear()


def _submit(factory, task):
    problem = factory(is_active=True, function_name="double")
    problem_set = ProblemSetFactory()
    ProblemSetMembershipFactory(problem_set=problem_set, problem=problem)
    visible = TestCaseFactory(problem=problem, inputs=[2], expected_output=4)
    hidden = TestCaseFactory(
        problem=problem, inputs=[5], expected_output=10, is_hidden=True
    )
    user = UserFactory()
    UserProfileFactory(user=user)
    outcome = task.apply(args=[problem.id, CODE, user.id, problem_set.id], throw=False)
    assert outcome.successful(), outcome.result
    submission = Submission.objects.get(user=user)
    return outcome.result, submission, visible, hidden


def _executions(submission):
    return {
        te.test_case_id: te
        for te in TestExecution.objects.filter(submission=submission)
    }


@PIPELINES
def test_forged_full_marks_report_scores_zero(container, factory, task):
    container.output = FORGED_FULL_MARKS + "\n"

    result, submission, visible, hidden = _submit(factory, task)

    assert result["score"] == 0
    assert submission.score == 0
    assert submission.passed_all_tests is False
    assert submission.completion_status != "complete"
    variation = CodeVariation.objects.get(submission=submission)
    assert (variation.tests_passed, variation.tests_total) == (0, 2)
    executions = _executions(submission)
    assert set(executions) == {visible.id, hidden.id}
    assert not any(te.passed for te in executions.values())


@PIPELINES
def test_forged_records_cannot_change_rows_or_expected_values(container, factory, task):
    """One true record, claims of success, and an extra row: scored 1 of 2."""
    records = [
        {"index": 0, "value": 4, "isSuccessful": True},
        {"index": 1, "value": 0, "isSuccessful": True, "expected_output": 0},
        {"index": 2, "value": 0, "isSuccessful": True},
    ]
    container.output = (
        FORGED_FULL_MARKS + "\n" + RESULT_MARKER + json.dumps(records) + "\n"
    )

    result, submission, visible, hidden = _submit(factory, task)

    assert result["score"] == 50
    assert submission.score == 50
    assert submission.passed_all_tests is False
    variation = CodeVariation.objects.get(submission=submission)
    assert (variation.tests_passed, variation.tests_total) == (1, 2)
    executions = _executions(submission)
    assert set(executions) == {visible.id, hidden.id}
    assert executions[visible.id].passed is True
    assert executions[hidden.id].passed is False
    assert executions[hidden.id].expected_output == 10


@PIPELINES
def test_counts_without_rows_score_zero(container, factory, task):
    """A result with full-marks counts but no rows must not be scored from them."""
    counts_only = {"testsPassed": 2, "totalTests": 2, "results": [], "success": True}

    with patch(f"{PIPELINE_MODULE}.run_code_submission", return_value=counts_only):
        result, submission, _visible, _hidden = _submit(factory, task)

    assert result["score"] == 0
    assert submission.score == 0
    assert submission.passed_all_tests is False
    assert submission.is_correct is False
    assert submission.completion_status == "incomplete"
    variation = CodeVariation.objects.get(submission=submission)
    assert variation.tests_passed == 0
    assert variation.score == 0
