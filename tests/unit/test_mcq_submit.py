"""
DB-backed tests for the live MCQ grading path: ``MCQHandler.submit``.

MCQ is graded synchronously inside the request by ``MCQHandler.submit``
(called from ``ActivitySubmissionView``). There is no Celery task for MCQ.

These tests replace the ones that used to run through the test-only
``execute_mcq_pipeline`` task (issue #198). What was carried over:

- completion_status is a valid model choice ("complete"/"partial"/"incomplete",
  never "completed") and the row passes ``full_clean()``
- the graded submission is persisted before ProgressService runs, so a
  ProgressService failure propagates without losing the grade
- ProgressService is called exactly once, with a row that is already graded
  in the database

What was not carried over, because the live path has no equivalent:

- celery_task_id idempotency (duplicate task id, race on the unique
  constraint): the sync path has no task id and no retry
- "create and grade roll back together": the view creates the Submission and
  the handler grades it in a second write, so they are not one transaction

Multi-select grading is covered here too; the removed task never supported it.
"""

import json
from itertools import combinations
from unittest.mock import patch

import pytest
from django.db import IntegrityError

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.models import UserProgress
from purplex.problems_app.tasks import pipeline
from purplex.submissions.models import Submission
from tests.factories import McqProblemFactory, SubmissionFactory

pytestmark = [pytest.mark.unit, pytest.mark.django_db]

PROGRESS = (
    "purplex.problems_app.services.progress_service.ProgressService.process_submission"
)


def _submit(problem, user, problem_set, raw_input):
    """Create a pending MCQ submission the way the view does, then grade it."""
    submission = SubmissionFactory(
        user=user,
        problem=problem,
        problem_set=problem_set,
        submission_type="mcq",
        raw_input=raw_input,
    )
    outcome = get_handler("mcq").submit(
        submission, raw_input, problem, {"problem_set": problem_set}
    )
    return submission, outcome


def _reload(submission):
    """Read the row back so assertions are about what was persisted."""
    return Submission.objects.get(pk=submission.pk)


@pytest.fixture
def single_select(db):
    """Single-select MCQ; 'b' is correct."""
    return McqProblemFactory(
        options=[
            {"id": "a", "text": "Wrong", "is_correct": False},
            {"id": "b", "text": "Right", "is_correct": True, "explanation": "Why"},
            {"id": "c", "text": "Wrong", "is_correct": False},
        ]
    )


@pytest.fixture
def multi_select(db):
    """Multi-select MCQ; 'a' and 'c' are correct, 'b' and 'd' are not."""
    return McqProblemFactory(
        allow_multiple=True,
        options=[
            {"id": "a", "text": "Right 1", "is_correct": True},
            {"id": "b", "text": "Wrong 1", "is_correct": False},
            {"id": "c", "text": "Right 2", "is_correct": True},
            {"id": "d", "text": "Wrong 2", "is_correct": False},
        ],
    )


class TestDeadMcqTaskIsGone:
    """There must be exactly one MCQ grading implementation."""

    def test_pipeline_module_has_no_mcq_task(self):
        assert not hasattr(pipeline, "execute_mcq_pipeline")
        assert not hasattr(pipeline, "_build_cached_mcq_result")

    def test_no_mcq_task_registered_with_celery(self):
        from purplex.celery_simple import app

        app.loader.import_default_modules()
        assert [name for name in app.tasks if "mcq" in name.lower()] == []


class TestSingleSelectPersistence:
    """What a single-select submission writes to the database."""

    @patch(PROGRESS)
    def test_correct_answer_is_complete_not_completed(
        self, _progress, single_select, user, problem_set
    ):
        """completion_status must be the model choice 'complete'.

        Regression: the value 'completed' is not a valid choice and Django does
        not enforce choices at the DB level, so it was persisted silently.
        """
        submission, outcome = _submit(single_select, user, problem_set, "b")

        saved = _reload(submission)
        assert saved.completion_status == "complete"
        assert saved.score == 100
        assert saved.is_correct is True
        assert saved.passed_all_tests is True
        assert saved.execution_status == "completed"
        assert saved.processed_code == "b"
        saved.full_clean()

        assert outcome.complete is True
        assert outcome.error is None
        assert outcome.result_data["completion_status"] == "complete"
        assert outcome.result_data["submission_id"] == str(saved.submission_id)

    @patch(PROGRESS)
    def test_wrong_answer_is_incomplete(
        self, _progress, single_select, user, problem_set
    ):
        submission, outcome = _submit(single_select, user, problem_set, "a")

        saved = _reload(submission)
        assert saved.completion_status == "incomplete"
        assert saved.score == 0
        assert saved.is_correct is False
        assert saved.passed_all_tests is False
        assert saved.execution_status == "completed"
        saved.full_clean()

        assert outcome.result_data["is_correct"] is False
        assert outcome.result_data["selected_option"] == {"id": "a", "text": "Wrong"}
        assert outcome.result_data["correct_option"] == {
            "id": "b",
            "text": "Right",
            "explanation": "Why",
        }

    @patch(PROGRESS)
    def test_surrounding_whitespace_is_ignored(
        self, _progress, single_select, user, problem_set
    ):
        submission, _ = _submit(single_select, user, problem_set, "  b\n")

        saved = _reload(submission)
        assert saved.is_correct is True
        assert saved.processed_code == "b"

    @patch(PROGRESS)
    def test_integer_option_ids_match_string_input(self, _progress, user, problem_set):
        """Option ids authored as JSON numbers still match the submitted string."""
        problem = McqProblemFactory(
            options=[
                {"id": 1, "text": "Wrong", "is_correct": False},
                {"id": 2, "text": "Right", "is_correct": True},
            ]
        )
        submission, _ = _submit(problem, user, problem_set, "2")

        assert _reload(submission).is_correct is True

    @patch(PROGRESS)
    def test_problem_without_correct_option_is_not_graded(
        self, mock_progress, user, problem_set
    ):
        """A misconfigured problem reports an error and leaves the row ungraded."""
        problem = McqProblemFactory(
            options=[
                {"id": "a", "text": "A", "is_correct": False},
                {"id": "b", "text": "B", "is_correct": False},
            ]
        )
        submission, outcome = _submit(problem, user, problem_set, "a")

        assert outcome.error == "Problem configuration error: no correct answer defined"
        saved = _reload(submission)
        assert saved.execution_status == "pending"
        assert saved.is_correct is False
        assert mock_progress.call_count == 0


class TestMultiSelectGrading:
    """Multi-select: partial credit, exact match required to pass."""

    @patch(PROGRESS)
    def test_exact_match_is_complete(self, _progress, multi_select, user, problem_set):
        submission, outcome = _submit(
            multi_select, user, problem_set, json.dumps(["a", "c"])
        )

        saved = _reload(submission)
        assert saved.score == 100
        assert saved.is_correct is True
        assert saved.passed_all_tests is True
        assert saved.completion_status == "complete"
        saved.full_clean()
        assert outcome.result_data["is_correct"] is True

    @patch(PROGRESS)
    def test_selection_order_does_not_matter(
        self, _progress, multi_select, user, problem_set
    ):
        submission, _ = _submit(multi_select, user, problem_set, json.dumps(["c", "a"]))

        assert _reload(submission).is_correct is True

    @patch(PROGRESS)
    def test_one_of_two_correct_is_partial(
        self, _progress, multi_select, user, problem_set
    ):
        submission, outcome = _submit(
            multi_select, user, problem_set, json.dumps(["a"])
        )

        saved = _reload(submission)
        assert saved.score == 50
        assert saved.is_correct is False
        assert saved.passed_all_tests is False
        assert saved.completion_status == "partial"
        saved.full_clean()
        assert outcome.result_data["score"] == 50
        assert outcome.result_data["completion_status"] == "partial"

    @patch(PROGRESS)
    def test_only_wrong_options_is_incomplete(
        self, _progress, multi_select, user, problem_set
    ):
        submission, _ = _submit(multi_select, user, problem_set, json.dumps(["b", "d"]))

        saved = _reload(submission)
        assert saved.score == 0
        assert saved.is_correct is False
        assert saved.completion_status == "incomplete"
        saved.full_clean()

    @patch(PROGRESS)
    def test_correct_plus_a_wrong_option_does_not_pass(
        self, _progress, multi_select, user, problem_set
    ):
        """Adding a wrong option to the right ones must not count as correct."""
        submission, outcome = _submit(
            multi_select, user, problem_set, json.dumps(["a", "b", "c"])
        )

        saved = _reload(submission)
        assert saved.score == 50  # two right minus one wrong, of two
        assert saved.is_correct is False
        assert saved.passed_all_tests is False
        assert saved.completion_status == "partial"
        saved.full_clean()
        assert outcome.result_data["is_correct"] is False

    @patch(PROGRESS)
    def test_score_is_right_minus_wrong_and_100_only_when_passed(
        self, _progress, user, problem_set
    ):
        """Every possible selection of 5 options, 3 of them correct."""
        correct = {"a", "b", "c"}
        problem = McqProblemFactory(
            allow_multiple=True,
            options=[
                {"id": i, "text": f"Option {i}", "is_correct": i in correct}
                for i in "abcde"
            ],
        )
        for size in range(1, 6):
            for chosen in combinations("abcde", size):
                submission, _ = _submit(
                    problem, user, problem_set, json.dumps(list(chosen))
                )
                right = len(correct & set(chosen))
                net = max(0, right - (size - right))
                assert submission.score == [0, 33, 66, 100][net], chosen
                assert submission.passed_all_tests is (set(chosen) == correct)
                assert (submission.score == 100) is submission.passed_all_tests

    @patch(PROGRESS)
    def test_ticking_every_option_earns_nothing_here(
        self, _progress, multi_select, user, problem_set
    ):
        submission, _ = _submit(
            multi_select, user, problem_set, json.dumps(["a", "b", "c", "d"])
        )

        saved = _reload(submission)
        assert saved.score == 0
        assert saved.is_correct is False
        assert saved.completion_status == "incomplete"

    @patch(PROGRESS)
    def test_duplicate_ids_are_counted_once(
        self, _progress, multi_select, user, problem_set
    ):
        submission, _ = _submit(multi_select, user, problem_set, json.dumps(["a", "a"]))

        saved = _reload(submission)
        assert saved.score == 50
        assert saved.is_correct is False

    @patch(PROGRESS)
    def test_result_lists_every_selected_and_correct_option(
        self, _progress, multi_select, user, problem_set
    ):
        _, outcome = _submit(multi_select, user, problem_set, json.dumps(["a", "b"]))

        rd = outcome.result_data
        assert [o["id"] for o in rd["selected_options"]] == ["a", "b"]
        assert [o["id"] for o in rd["correct_options"]] == ["a", "c"]
        # Same lists in the nested serializer output the history view uses
        assert [o["id"] for o in rd["result"]["selected_options"]] == ["a", "b"]
        assert [o["id"] for o in rd["result"]["correct_options"]] == ["a", "c"]
        assert rd["result"]["is_correct"] is False


class TestProgressOrdering:
    """The grade is written before ProgressService runs."""

    def test_progress_called_once_with_graded_row(
        self, single_select, user, problem_set
    ):
        seen = []

        def capture(submission):
            row = Submission.objects.get(pk=submission.pk)
            seen.append((row.execution_status, row.score, row.completion_status))

        with patch(PROGRESS, side_effect=capture):
            _submit(single_select, user, problem_set, "b")

        assert seen == [("completed", 100, "complete")]

    @patch(PROGRESS)
    def test_progress_called_once_for_wrong_answer(
        self, mock_progress, single_select, user, problem_set
    ):
        _submit(single_select, user, problem_set, "a")

        assert mock_progress.call_count == 1

    @pytest.mark.parametrize(
        "error",
        [
            IntegrityError("F() expression crash in progress rollup"),
            ValueError("unexpected progress failure"),
        ],
        ids=["integrity_error", "value_error"],
    )
    def test_progress_failure_propagates_and_grade_is_kept(
        self, error, single_select, user, problem_set
    ):
        """A ProgressService failure is not swallowed and does not undo the grade."""
        submission = SubmissionFactory(
            user=user,
            problem=single_select,
            problem_set=problem_set,
            submission_type="mcq",
            raw_input="b",
        )

        with patch(PROGRESS, side_effect=error):
            with pytest.raises(type(error), match=str(error).split(" ")[0]):
                get_handler("mcq").submit(
                    submission, "b", single_select, {"problem_set": problem_set}
                )

        saved = _reload(submission)
        assert saved.completion_status == "complete"
        assert saved.score == 100
        assert saved.is_correct is True
        assert saved.execution_status == "completed"


class TestProgressRollup:
    """End to end through the real ProgressService: who gets marked complete."""

    def _progress(self, user, problem):
        return UserProgress.objects.get(user=user, problem=problem)

    def test_correct_single_select_completes_the_problem(
        self, single_select, user, problem_set
    ):
        _submit(single_select, user, problem_set, "b")

        progress = self._progress(user, single_select)
        assert progress.is_completed is True
        assert progress.status == "completed"
        assert progress.best_score == 100
        assert progress.attempts == 1

    def test_wrong_single_select_does_not_complete(
        self, single_select, user, problem_set
    ):
        _submit(single_select, user, problem_set, "a")

        progress = self._progress(user, single_select)
        assert progress.is_completed is False
        assert progress.status == "in_progress"
        assert progress.best_score == 0

    def test_exact_multi_select_completes_the_problem(
        self, multi_select, user, problem_set
    ):
        _submit(multi_select, user, problem_set, json.dumps(["a", "c"]))

        progress = self._progress(user, multi_select)
        assert progress.is_completed is True
        assert progress.grade == "complete"

    def test_partial_multi_select_does_not_complete(
        self, multi_select, user, problem_set
    ):
        _submit(multi_select, user, problem_set, json.dumps(["a"]))

        progress = self._progress(user, multi_select)
        assert progress.is_completed is False
        assert progress.status == "in_progress"
        assert progress.grade == "partial"
        assert progress.best_score == 50

    def test_selecting_every_option_does_not_complete(
        self, multi_select, user, problem_set
    ):
        """Ticking all the boxes must never mark a multi-select problem done."""
        _submit(multi_select, user, problem_set, json.dumps(["a", "b", "c", "d"]))

        progress = self._progress(user, multi_select)
        assert progress.is_completed is False
        assert progress.status == "in_progress"
        assert progress.completion_percentage < 100
