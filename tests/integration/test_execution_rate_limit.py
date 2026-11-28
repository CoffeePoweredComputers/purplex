"""The execution rate limit, end to end through the grading pipelines (#196).

The pipelines used to key the limit on ``task_{variation_index}``, a key shared
by every student on the platform, and to grade a refused run as zero passed
tests. These tests run the real pipeline tasks against a real
``DockerExecutionService`` (real settings, real cache, real rate-limit code);
only the Docker daemon and the AI call are faked.
"""

import datetime
import json
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache

from purplex.problems_app.services.docker_execution_service import (
    DockerExecutionService,
    ExecutionRateLimitedError,
)
from purplex.problems_app.tasks.pipeline import (
    execute_debug_fix_pipeline,
    execute_eipl_pipeline,
    execute_probeable_code_pipeline,
)
from purplex.submissions.models import CodeVariation, Submission, TestExecution
from purplex.submissions.services import SubmissionService
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    ProbeableCodeProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    TestCaseFactory,
    UserFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

SERVICE_MODULE = "purplex.problems_app.services.docker_execution_service"
PIPELINE_MODULE = "purplex.problems_app.tasks.pipeline"
# One fixed instant, so a test can never straddle the per-minute window.
FROZEN_NOW = datetime.datetime(2026, 1, 15, 12, 0, 30, tzinfo=datetime.UTC)

CORRECT_CODE = "def double(x):\n    return x * 2"
FIVE_VARIATIONS = [
    "def double(x):\n    return x * 2",
    "def double(x):\n    return 2 * x",
    "def double(x):\n    return x + x",
    "def double(n):\n    return n * 2",
    "def double(n):\n    return n + n",
]


def _all_tests_pass(code: str) -> dict:
    """Stand-in for the container: every test case passes."""
    results = [
        {
            "test_number": i + 1,
            "inputs": inputs,
            "expected_output": expected,
            "actual_output": expected,
            "isSuccessful": True,
            "error": None,
            "function_call": f"double({inputs[0]})",
        }
        for i, (inputs, expected) in enumerate([([2], 4), ([5], 10)])
    ]
    return {
        "success": True,
        "output": json.dumps(
            {"testsPassed": 2, "totalTests": 2, "results": results, "success": True}
        ),
        "error": None,
    }


@pytest.fixture
def sandbox():
    """A real DockerExecutionService wired into the pipelines.

    ``sandbox.runs`` is the mock standing in for the container; its call count
    is the number of sandbox executions that actually happened.
    """
    cache.clear()
    with (
        patch("docker.from_env", return_value=MagicMock()),
        patch.object(DockerExecutionService, "_ensure_image_exists"),
        patch.object(DockerExecutionService, "_init_pool"),
        patch.object(DockerExecutionService, "_start_health_monitor"),
    ):
        service = DockerExecutionService()
    with (
        patch.object(
            service, "_execute_in_container", side_effect=_all_tests_pass
        ) as runs,
        patch(
            "purplex.problems_app.services.docker_service_factory"
            ".get_shared_docker_service",
            return_value=service,
        ),
        patch(f"{SERVICE_MODULE}.timezone") as frozen_clock,
        patch(f"{PIPELINE_MODULE}.publish_progress"),
        patch(f"{PIPELINE_MODULE}.publish_completion"),
        patch("purplex.submissions.services.ProgressService.process_submission"),
    ):
        frozen_clock.now.return_value = FROZEN_NOW
        service.runs = runs
        yield service
    service._closed = True
    cache.clear()


def _student():
    user = UserFactory()
    UserProfileFactory(user=user)
    return user


def _problem(factory):
    problem = factory(is_active=True, function_name="double")
    problem_set = ProblemSetFactory()
    ProblemSetMembershipFactory(problem_set=problem_set, problem=problem)
    TestCaseFactory(problem=problem, inputs=[2], expected_output=4)
    TestCaseFactory(problem=problem, inputs=[5], expected_output=10)
    return problem, problem_set


@pytest.fixture
def eipl():
    return _problem(
        lambda **kw: EiplProblemFactory(requires_highlevel_comprehension=False, **kw)
    )


def _submit_eipl(user, problem, problem_set, variations, submission_id=None):
    with patch(
        f"{PIPELINE_MODULE}.generate_variations_helper", return_value=variations
    ) as generate:
        outcome = execute_eipl_pipeline.apply(
            args=[
                problem.id,
                "Doubles the input",
                user.id,
                problem_set.id,
                None,
                submission_id,
            ],
            throw=False,
        )
    return outcome, generate


class TestStudentsDoNotShareALimit:
    def test_two_students_are_not_throttled_by_each_other(self, sandbox, eipl):
        """Student A using up A's limit must leave student B untouched.

        With the shared ``task_0`` key, A's submission consumed the one slot
        and B's correct answer was graded 0.
        """
        problem, problem_set = eipl
        sandbox.rate_limit_per_minute = 1
        alice, bob = _student(), _student()

        a, _ = _submit_eipl(alice, problem, problem_set, [CORRECT_CODE])
        b, _ = _submit_eipl(bob, problem, problem_set, [CORRECT_CODE])

        assert a.successful() and b.successful()
        assert a.result["score"] == 100
        assert b.result["score"] == 100
        assert sandbox.runs.call_count == 2

    def test_many_students_in_one_minute_are_all_graded(self, sandbox, eipl):
        """A lab section submitting together: more students than the limit."""
        problem, problem_set = eipl
        sandbox.rate_limit_per_minute = 2

        scores = [
            _submit_eipl(_student(), problem, problem_set, FIVE_VARIATIONS)[0].result[
                "score"
            ]
            for _ in range(6)
        ]

        assert scores == [100] * 6
        assert sandbox.runs.call_count == 6 * 5


class TestOneSubmissionCountsOnce:
    def test_multi_variation_submission_is_not_self_throttled(self, sandbox, eipl):
        """Five sandbox runs for one submission cost one unit, not five.

        Keying each run on the real student (the naive fix) would refuse runs
        3-5 of the first submission here.
        """
        problem, problem_set = eipl
        sandbox.rate_limit_per_minute = 2
        student = _student()

        outcome, _ = _submit_eipl(student, problem, problem_set, FIVE_VARIATIONS)

        assert outcome.successful()
        assert outcome.result["score"] == 100
        assert sandbox.runs.call_count == 5
        submission = Submission.objects.get(user=student)
        assert submission.code_variations.count() == 5
        assert all(
            v.tests_passed == 2 and v.tests_total == 2
            for v in submission.code_variations.all()
        )

    def test_student_gets_the_configured_number_of_submissions(self, sandbox, eipl):
        """The limit is N submissions per minute, each with all its runs."""
        problem, problem_set = eipl
        sandbox.rate_limit_per_minute = 3
        student = _student()

        outcomes = [
            _submit_eipl(student, problem, problem_set, FIVE_VARIATIONS)[0]
            for _ in range(4)
        ]

        assert [o.successful() for o in outcomes] == [True, True, True, False]
        assert [o.result["score"] for o in outcomes[:3]] == [100, 100, 100]
        assert isinstance(outcomes[3].result, ExecutionRateLimitedError)
        assert sandbox.runs.call_count == 3 * 5


class TestThrottledRunIsNotGraded:
    def test_throttled_eipl_submission_fails_without_a_grade(self, sandbox, eipl):
        problem, problem_set = eipl
        sandbox.rate_limit_per_minute = 1
        student = _student()

        first, _ = _submit_eipl(student, problem, problem_set, [CORRECT_CODE])
        assert first.result["score"] == 100

        # The view creates the row before queueing the task.
        pending = SubmissionService.create_submission(
            user=student,
            problem=problem,
            raw_input="Doubles the input",
            submission_type="eipl",
            problem_set=problem_set,
        )
        with patch(f"{PIPELINE_MODULE}.publish_error") as publish_error:
            second, generate = _submit_eipl(
                student,
                problem,
                problem_set,
                [CORRECT_CODE],
                submission_id=str(pending.submission_id),
            )

        # The task failed as an infrastructure error with a distinct type...
        assert second.failed()
        assert isinstance(second.result, ExecutionRateLimitedError)
        assert second.result.error_type == "rate_limited"
        publish_error.assert_called_once()
        assert "Too many submissions" in publish_error.call_args[0][1]

        # ...before any sandbox run was spent on it...
        generate.assert_called_once()
        assert sandbox.runs.call_count == 1

        # ...and nothing was graded: no completed 0-score row, no test results.
        pending.refresh_from_db()
        assert pending.execution_status == "pending"
        assert pending.completion_status != "complete"
        assert pending.passed_all_tests is False
        assert pending.celery_task_id in (None, "")
        assert CodeVariation.objects.filter(submission=pending).count() == 0
        assert TestExecution.objects.filter(submission=pending).count() == 0
        graded = Submission.objects.filter(user=student, execution_status="completed")
        assert [s.score for s in graded] == [100]

    @pytest.mark.parametrize(
        "factory, task",
        [
            (DebugFixProblemFactory, execute_debug_fix_pipeline),
            (ProbeableCodeProblemFactory, execute_probeable_code_pipeline),
        ],
        ids=["debug_fix", "probeable_code"],
    )
    def test_throttled_code_submission_fails_without_a_grade(
        self, sandbox, factory, task
    ):
        problem, problem_set = _problem(factory)
        sandbox.rate_limit_per_minute = 1
        student, other = _student(), _student()
        args = [problem.id, CORRECT_CODE, None, problem_set.id]

        def submit(user):
            return task.apply(args=[*args[:2], user.id, args[3]], throw=False)

        first = submit(student)
        assert first.successful()
        assert first.result["score"] == 100

        with patch(f"{PIPELINE_MODULE}.publish_error"):
            second = submit(student)

        assert second.failed()
        assert isinstance(second.result, ExecutionRateLimitedError)
        assert sandbox.runs.call_count == 1
        # Only the first, real run produced a submission; the refused one left
        # no graded 0-score row behind.
        assert [s.score for s in Submission.objects.filter(user=student)] == [100]

        # Another student is unaffected by this student being throttled.
        third = submit(other)
        assert third.successful()
        assert third.result["score"] == 100
