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
    RESULT_MARKER,
    SANDBOX_ERROR_MESSAGE,
    SANDBOX_ERROR_TYPE,
    DockerExecutionService,
    ExecutionRateLimitedError,
    SandboxExecutionError,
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
    """Stand-in for the container: double() returned the right value each time.

    The container only reports the values; the service grades them on the host
    against the problem's test cases (double(2) == 4, double(5) == 10).
    """
    records = [{"index": 0, "value": 4}, {"index": 1, "value": 10}]
    return {
        "success": True,
        "output": RESULT_MARKER + json.dumps(records) + "\n",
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


def _sandbox_breaks(code: str) -> dict:
    """Stand-in for the container: exec_run raised after the code may have started."""
    return {
        "success": False,
        "output": "",
        "error": SANDBOX_ERROR_MESSAGE,
        "error_type": SANDBOX_ERROR_TYPE,
    }


class TestSandboxErrorIsNotGraded:
    """A run the sandbox broke fails the task; it is never stored as a 0 (#212).

    The student is told to submit again, so the broken run must leave no
    graded submission (and so no attempt) behind, exactly like a throttled one.
    """

    def test_eipl_submission_with_a_broken_run_fails_without_a_grade(
        self, sandbox, eipl
    ):
        problem, problem_set = eipl
        student = _student()
        runs = iter(range(5))

        def third_run_breaks(code):
            return _sandbox_breaks(code) if next(runs) == 2 else _all_tests_pass(code)

        sandbox.runs.side_effect = third_run_breaks
        pending = SubmissionService.create_submission(
            user=student,
            problem=problem,
            raw_input="Doubles the input",
            submission_type="eipl",
            problem_set=problem_set,
        )

        with patch(f"{PIPELINE_MODULE}.publish_error") as publish_error:
            outcome, _ = _submit_eipl(
                student,
                problem,
                problem_set,
                FIVE_VARIATIONS,
                submission_id=str(pending.submission_id),
            )

        # The task failed as an infrastructure error with a distinct type...
        assert outcome.failed()
        assert isinstance(outcome.result, SandboxExecutionError)
        assert outcome.result.error_type == "sandbox_error"
        publish_error.assert_called_once()
        assert publish_error.call_args[0][1] == SANDBOX_ERROR_MESSAGE

        # ...after every variation's run had finished (none is cut off)...
        assert sandbox.runs.call_count == 5

        # ...and nothing was graded, although four variations passed.
        pending.refresh_from_db()
        assert pending.execution_status != "completed"
        assert pending.completion_status != "complete"
        assert pending.passed_all_tests is False
        assert CodeVariation.objects.filter(submission=pending).count() == 0
        assert TestExecution.objects.filter(submission=pending).count() == 0
        assert not Submission.objects.filter(
            user=student, execution_status="completed"
        ).exists()

    @pytest.mark.parametrize(
        "factory, task",
        [
            (DebugFixProblemFactory, execute_debug_fix_pipeline),
            (ProbeableCodeProblemFactory, execute_probeable_code_pipeline),
        ],
        ids=["debug_fix", "probeable_code"],
    )
    def test_code_submission_with_a_broken_run_fails_without_a_grade(
        self, sandbox, factory, task
    ):
        problem, problem_set = _problem(factory)
        sandbox.rate_limit_per_minute = 2
        student = _student()
        args = [problem.id, CORRECT_CODE, student.id, problem_set.id]

        sandbox.runs.side_effect = _sandbox_breaks
        with patch(f"{PIPELINE_MODULE}.publish_error") as publish_error:
            broken = task.apply(args=args, throw=False)

        assert broken.failed()
        assert isinstance(broken.result, SandboxExecutionError)
        publish_error.assert_called_once()
        assert publish_error.call_args[0][1] == SANDBOX_ERROR_MESSAGE
        assert sandbox.runs.call_count == 1
        # No graded 0-score row, so no attempt was used up.
        assert not Submission.objects.filter(user=student).exists()

        # Submitting again, as the message asks, is graded normally.
        sandbox.runs.side_effect = _all_tests_pass
        again = task.apply(args=args, throw=False)

        assert again.successful(), again.result
        assert again.result["score"] == 100
        assert [s.score for s in Submission.objects.filter(user=student)] == [100]

        # The broken run stays charged against the execution rate limit: it
        # did start a run, and the limit is what protects the sandbox.
        with patch(f"{PIPELINE_MODULE}.publish_error"):
            third = task.apply(args=args, throw=False)

        assert isinstance(third.result, ExecutionRateLimitedError)
        assert sandbox.runs.call_count == 2


def _docker_must_not_be_touched():
    """Make any attempt to obtain the Docker service fail the task."""
    return patch(
        "purplex.problems_app.services.docker_service_factory"
        ".get_shared_docker_service",
        side_effect=AssertionError("the Docker service must not be constructed"),
    )


class TestNothingToRunCostsNothing:
    """A submission with no sandbox run to make is not charged and needs no Docker.

    Admission exists to protect the sandbox. Charging (or building the Docker
    service) for a submission that will not run anything would refuse or break
    submissions that used to complete without Docker.
    """

    def test_zero_variation_eipl_submission_completes_without_docker(
        self, sandbox, eipl
    ):
        problem, problem_set = eipl
        student = _student()

        with _docker_must_not_be_touched():
            outcome, generate = _submit_eipl(student, problem, problem_set, [])

        assert outcome.successful(), outcome.result
        generate.assert_called_once()
        assert outcome.result["score"] == 0
        assert sandbox.runs.call_count == 0
        submission = Submission.objects.get(user=student)
        assert submission.execution_status == "completed"
        assert submission.score == 0
        assert submission.code_variations.count() == 0

    def test_zero_variation_eipl_submission_is_not_charged(self, sandbox, eipl):
        """It neither spends the student's budget nor is refused by it."""
        problem, problem_set = eipl
        sandbox.rate_limit_per_minute = 1
        student = _student()

        empty_first, _ = _submit_eipl(student, problem, problem_set, [])
        real, _ = _submit_eipl(student, problem, problem_set, [CORRECT_CODE])
        empty_after_limit, _ = _submit_eipl(student, problem, problem_set, [])

        assert empty_first.successful(), empty_first.result
        assert real.successful(), real.result
        assert real.result["score"] == 100
        assert empty_after_limit.successful(), empty_after_limit.result
        assert sandbox.runs.call_count == 1

    @pytest.mark.parametrize(
        "factory, task",
        [
            (DebugFixProblemFactory, execute_debug_fix_pipeline),
            (ProbeableCodeProblemFactory, execute_probeable_code_pipeline),
        ],
        ids=["debug_fix", "probeable_code"],
    )
    def test_code_submission_with_no_test_cases_completes_without_docker(
        self, sandbox, factory, task
    ):
        problem = factory(is_active=True, function_name="double")
        problem_set = ProblemSetFactory()
        ProblemSetMembershipFactory(problem_set=problem_set, problem=problem)
        sandbox.rate_limit_per_minute = 1
        student = _student()
        args = [problem.id, CORRECT_CODE, student.id, problem_set.id]

        with _docker_must_not_be_touched():
            outcomes = [task.apply(args=args, throw=False) for _ in range(2)]

        # Neither is refused although the limit is 1: nothing was charged.
        assert [o.successful() for o in outcomes] == [True, True], [
            o.result for o in outcomes
        ]
        assert [o.result["score"] for o in outcomes] == [0, 0]
        assert sandbox.runs.call_count == 0
        graded = Submission.objects.filter(user=student)
        assert [s.execution_status for s in graded] == ["completed", "completed"]
        assert [s.passed_all_tests for s in graded] == [False, False]


class TestThrottlingIsNotReportedToSentry:
    """Being throttled is expected behaviour, not an error to page anyone about.

    Sentry hears about a failed task three ways: the pipeline's explicit
    ``capture_exception``, an ERROR log record (LoggingIntegration turns those
    into events), and CeleryIntegration, which skips exceptions listed in the
    task's ``throws``. All three must stay quiet for a rate-limit refusal.
    """

    @pytest.fixture
    def sentry(self):
        with (
            patch(f"{PIPELINE_MODULE}.sentry_sdk", create=True) as sentry_sdk,
            patch(f"{PIPELINE_MODULE}.SENTRY_AVAILABLE", True),
            patch(f"{PIPELINE_MODULE}.publish_error"),
        ):
            yield sentry_sdk

    @pytest.fixture
    def pipeline_log(self):
        """The pipeline's logger (the ``purplex`` loggers do not propagate)."""
        with patch(f"{PIPELINE_MODULE}.logger") as pipeline_logger:
            yield pipeline_logger

    @staticmethod
    def _assert_nothing_logged_as_an_error(pipeline_log):
        pipeline_log.error.assert_not_called()
        pipeline_log.exception.assert_not_called()
        pipeline_log.critical.assert_not_called()

    def test_throttled_eipl_submission_is_not_captured(
        self, sandbox, eipl, sentry, pipeline_log
    ):
        problem, problem_set = eipl
        sandbox.rate_limit_per_minute = 1
        student = _student()
        _submit_eipl(student, problem, problem_set, [CORRECT_CODE])
        pipeline_log.reset_mock()
        sentry.reset_mock()

        second, _ = _submit_eipl(student, problem, problem_set, [CORRECT_CODE])

        assert isinstance(second.result, ExecutionRateLimitedError)
        sentry.capture_exception.assert_not_called()
        self._assert_nothing_logged_as_an_error(pipeline_log)
        refusals = [
            call.args[0]
            for call in pipeline_log.warning.call_args_list
            if "rate limit" in call.args[0]
        ]
        assert len(refusals) == 1
        assert f"user_id={student.id}" in refusals[0]
        # The Sentry transaction is closed, not left open, and not as "ok".
        transaction = sentry.start_transaction.return_value
        transaction.finish.assert_called_once()
        transaction.set_status.assert_called_once_with("resource_exhausted")

    @pytest.mark.parametrize(
        "factory, task",
        [
            (DebugFixProblemFactory, execute_debug_fix_pipeline),
            (ProbeableCodeProblemFactory, execute_probeable_code_pipeline),
        ],
        ids=["debug_fix", "probeable_code"],
    )
    def test_throttled_code_submission_is_not_captured(
        self, sandbox, sentry, pipeline_log, factory, task
    ):
        problem, problem_set = _problem(factory)
        sandbox.rate_limit_per_minute = 1
        student = _student()
        args = [problem.id, CORRECT_CODE, student.id, problem_set.id]
        assert task.apply(args=args, throw=False).successful()
        pipeline_log.reset_mock()

        second = task.apply(args=args, throw=False)

        assert isinstance(second.result, ExecutionRateLimitedError)
        sentry.capture_exception.assert_not_called()
        self._assert_nothing_logged_as_an_error(pipeline_log)
        assert any(
            "rate limit" in call.args[0] for call in pipeline_log.warning.call_args_list
        )

    @pytest.mark.parametrize(
        "task",
        [
            execute_eipl_pipeline,
            execute_debug_fix_pipeline,
            execute_probeable_code_pipeline,
        ],
        ids=["eipl", "debug_fix", "probeable_code"],
    )
    def test_task_declares_the_refusal_as_expected(self, task):
        """``throws`` is what Celery and Sentry's CeleryIntegration consult."""
        assert ExecutionRateLimitedError in task.throws

    def test_a_real_failure_is_still_captured(self, sandbox, eipl, sentry):
        """Only throttling is silenced; other pipeline failures still reach Sentry."""
        problem, problem_set = eipl
        student = _student()
        boom = RuntimeError("AI provider down")

        with patch(f"{PIPELINE_MODULE}.generate_variations_helper", side_effect=boom):
            outcome = execute_eipl_pipeline.apply(
                args=[problem.id, "Doubles the input", student.id, problem_set.id],
                throw=False,
            )

        assert outcome.failed()
        sentry.capture_exception.assert_called_once()
        assert sentry.capture_exception.call_args[0][0] is boom
        sentry.start_transaction.return_value.set_status.assert_called_once_with(
            "error"
        )
