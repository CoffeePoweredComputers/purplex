"""Student-facing visibility rules for submission results.

Pure helpers with no Django dependencies. Storage is never truncated; these
helpers only shape what a student sees after a submission.
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from purplex.problems_app.models import ProblemSet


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
