"""Student-facing visibility rules for submission results.

Pure helpers with no Django dependencies. Storage is never truncated; these
helpers only shape what a student sees after a submission.
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from purplex.problems_app.models import Problem, ProblemSet, UserProgress
    from purplex.submissions.models import Submission


def correct_answer_revealed(problem_set: "ProblemSet | None") -> bool:
    """Whether students are shown an MCQ's correct answer after a submission.

    The problem set decides (``ProblemSet.reveal_mcq_answers``), never the
    problem, so one MCQ can behave differently in each set. This is the only
    reader of that setting: the MCQ handler builds every result with it and
    ``StudentService.get_handler_config`` reports it to the client.

    Args:
        problem_set: The set the submission was made in, or the problem is
            shown in. With None no setting applies, so nothing is revealed.
    """
    return problem_set is not None and problem_set.reveal_mcq_answers


# With the correct answer withheld, students are told right or wrong only: a
# partial score would say how much of their selection is right. These helpers
# give what a student payload may say instead of the stored value. They go by
# whether the answer passed, not by a score of 100: before right-minus-wrong
# scoring, selecting every option stored 100 without passing.


def submission_outcome_shown(submission: "Submission") -> dict[str, Any]:
    """The ``score`` and ``completion_status`` a student is shown."""
    if submission.submission_type != "mcq" or correct_answer_revealed(
        submission.problem_set
    ):
        return {
            "score": submission.score,
            "completion_status": submission.completion_status,
        }
    passed = submission.passed_all_tests
    return {
        "score": 100 if passed else 0,
        "completion_status": "complete" if passed else "incomplete",
    }


def _hides_partial_progress(
    problem: "Problem", problem_set: "ProblemSet | None"
) -> bool:
    # The class, not problem_type: a problem loaded through select_related can
    # be a base Problem, which has no type.
    is_mcq = problem.get_real_instance_class()._meta.model_name == "mcqproblem"
    return is_mcq and not correct_answer_revealed(problem_set)


def progress_shown(progress: "UserProgress") -> dict[str, Any]:
    """The score-derived progress fields a student is shown."""
    shown = {
        "best_score": progress.best_score,
        "completion_percentage": progress.completion_percentage,
        "grade": progress.grade,
    }
    if _hides_partial_progress(progress.problem, progress.problem_set):
        completed = progress.is_completed
        shown["best_score"] = shown["completion_percentage"] = 100 if completed else 0
        if progress.grade == "partial":
            shown["grade"] = "incomplete"
    return shown


def truncate_to_first_failure(
    rows: list[dict[str, Any]], *, passed_key: str
) -> tuple[list[dict[str, Any]], int]:
    """Keep rows up to and including the first failing row; lock the rest.

    Probeable Problems show a student only the first failing test after a
    submission and lock the remaining tests, so the test suite cannot stand in
    for probing (Denny et al., ITiCSE 2025, Section 4.2; Tang et al., ACE 2026,
    Section 3.1.5: "Subsequent test cases are intentionally locked to
    discourage students from discovering remaining ambiguities from viewing
    test cases").

    Args:
        rows: Test result rows in execution order.
        passed_key: Key whose truthy value marks a row as passed.

    Returns:
        A tuple ``(visible_rows, locked_count)`` where ``locked_count`` is
        ``len(rows) - len(visible_rows)``. If every row passes, nothing is
        locked.
    """
    visible: list[dict[str, Any]] = []
    for row in rows:
        visible.append(row)
        if not row.get(passed_key):
            break
    return visible, len(rows) - len(visible)
