"""Student-facing test ladder shared by the probeable activity types.

``probeable_code`` (the student's code) and ``probeable_spec`` (one version the
LLM wrote from the student's explanation) both grade a single piece of code and
show its tests as one ordered ladder: visible rows up to and including the
first visible failure, the rest locked (see ``truncate_to_first_failure``).
Hidden tests are no rungs of it: students get their counts, so a hidden test is
never the failure shown in detail (see ``student_tests``).
"""

from typing import TYPE_CHECKING, Any

from .student_tests import build_version_result

if TYPE_CHECKING:
    from purplex.problems_app.models import Problem
    from purplex.submissions.models import Submission


def build_test_ladder(
    submission: "Submission", problem: "Problem", *, show_hidden: bool = False
) -> list[dict[str, Any]]:
    """Return the single-entry ladder for a submission's graded code.

    Pass counts cover every test; only the rows are truncated.

    Returns:
        ``[]`` when the submission has no code variation, otherwise one
        ``build_version_result`` dict with ``lockedCount`` and
        ``visibleCount``.
    """
    if (
        not hasattr(submission, "code_variations")
        or not submission.code_variations.exists()
    ):
        return []

    variation = submission.code_variations.first()
    if not variation:
        return []
    return [
        build_version_result(variation, problem, show_hidden=show_hidden, ladder=True)
    ]
