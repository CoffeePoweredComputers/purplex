"""The one place that turns stored test executions into what a viewer is sent.

The result of a hidden test (``TestExecution.hidden_from_students``: hidden when
it ran, hidden now, or hidden when the author deleted it) must not reach
students: no inputs, no expected or actual output, no error text, and no sign of
which hidden test failed. They get counts only (``hidden_tests``: ``{"passed", "total"}``).
Course staff see every row (``CourseService.sees_hidden_tests``).

Storage stays complete; rows are left out here, when they are read. Every
student-facing result (live result, history, last submission, embed) is built
with these functions, and ``tests/unit/test_hidden_test_architecture.py``
fails when another module reads a stored test's values.
"""

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from django.db import DatabaseError

from .base import ActivityHandler
from .result_visibility import truncate_to_first_failure

if TYPE_CHECKING:
    from purplex.problems_app.models import Problem
    from purplex.submissions.models import CodeVariation, TestExecution

# Shown on a visible test instead of the output of a run that stopped early:
# its tests shared one process, so its output can hold a hidden input.
RUN_STOPPED_MESSAGE = "The run stopped before all tests finished."


def task_error_shown(error: object) -> str:
    """What a student is told when their submission's task failed.

    A database error quotes the row it could not store: a test's values.
    """
    if isinstance(error, DatabaseError):
        return "Your submission could not be saved. Please try again."
    return str(error)


def split_hidden(
    executions: "Iterable[TestExecution]", *, show_hidden: bool
) -> "tuple[list[TestExecution], dict[str, int] | None]":
    """Separate the tests a viewer sees from the hidden ones.

    Args:
        executions: Stored results in execution order, ``test_case`` loaded.
        show_hidden: The viewer is staff: nothing is separated.

    Returns:
        ``(visible, hidden_tests)``. ``hidden_tests`` is None when nothing
        was left out.
    """
    executions = list(executions)
    if show_hidden:
        return executions, None
    hidden = [e for e in executions if e.hidden_from_students]
    if not hidden:
        return executions, None
    return (
        [e for e in executions if not e.hidden_from_students],
        {"passed": sum(1 for e in hidden if e.passed), "total": len(hidden)},
    )


def _error_shown(
    execution: "TestExecution", hidden_tests: dict[str, int] | None
) -> str | None:
    # Imported here: the services package imports the handlers.
    from purplex.problems_app.services.test_grading import (
        RUN_STOPPED_ERROR_TYPE,
        load_error,
    )

    if hidden_tests and execution.error_type == RUN_STOPPED_ERROR_TYPE:
        return load_error(execution.error_message or "") or RUN_STOPPED_MESSAGE
    return execution.error_message


def build_version_result(
    variation: "CodeVariation",
    problem: "Problem",
    *,
    show_hidden: bool,
    ladder: bool = False,
    placeholders: bool = False,
) -> dict[str, Any]:
    """The tests of one graded version of code, in the handlers' result shape.

    ``testsPassed`` and ``totalTests`` count every test, hidden ones included.

    Args:
        variation: The graded code.
        problem: The problem, for the displayed calls.
        show_hidden: The viewer is staff.
        ladder: Lock the visible rows after the first visible failure
            (probeable types) and report ``lockedCount``/``visibleCount``.
        placeholders: Without stored executions, list one row per counted
            test that says its details are not available.
    """
    language = ActivityHandler._display_language(problem)
    executions, hidden_tests = split_hidden(
        variation.test_executions.all()
        .order_by("execution_order")
        .select_related("test_case"),
        show_hidden=show_hidden,
    )
    rows = [
        {
            "isSuccessful": execution.passed,
            "function_call": ActivityHandler._format_function_call(
                problem.function_name, execution.input_values, language
            ),
            "expected_output": execution.expected_output,
            "actual_output": execution.actual_output,
            "error": _error_shown(execution, hidden_tests),
        }
        for execution in executions
    ]
    if placeholders and not rows and hidden_tests is None:
        rows = [
            {
                "isSuccessful": passed,
                "function_call": f"{problem.function_name}(test_case_{i + 1})",
                "expected_output": "Test details not available",
                "actual_output": "Passed" if passed else "Failed",
                "error": "" if passed else "Test failed (details not available)",
            }
            for i, passed in enumerate(_placeholder_outcomes(variation))
        ]

    result: dict[str, Any] = {
        "success": variation.tests_passed == variation.tests_total
        and variation.tests_total > 0,
        "testsPassed": variation.tests_passed,
        "totalTests": variation.tests_total,
    }
    if ladder:
        rows, locked = truncate_to_first_failure(rows, passed_key="isSuccessful")
        result["lockedCount"] = locked
        result["visibleCount"] = len(rows)
    result["test_results"] = rows
    result["results"] = rows  # Duplicate for frontend compatibility
    result["hidden_tests"] = hidden_tests
    return result


def build_history_tests(
    executions: "Iterable[TestExecution]",
    *,
    show_hidden: bool,
    ladder: bool,
    placeholders_for: "CodeVariation | None" = None,
) -> dict[str, Any]:
    """The tests of one attempt (or one of its versions), in the history shape.

    Args:
        executions: Stored results in execution order, ``test_case`` loaded.
        show_hidden: The viewer is staff.
        ladder: Lock the visible rows after the first visible failure.
        placeholders_for: The version to list placeholder rows for when it
            has no stored executions.

    Returns:
        ``test_results`` and ``hidden_tests``, and ``locked_count`` with
        ``ladder``.
    """
    executions, hidden_tests = split_hidden(executions, show_hidden=show_hidden)
    rows = [
        {
            "test_case_id": execution.test_case_id,
            "passed": execution.passed,
            "expected": execution.expected_output,
            "actual": execution.actual_output,
            "error_message": _error_shown(execution, hidden_tests),
            "inputs": execution.input_values,
        }
        for execution in executions
    ]
    if placeholders_for is not None and not rows and hidden_tests is None:
        rows = [
            {
                "test_case_id": None,
                "passed": passed,
                "expected": "Test details not available",
                "actual": "Passed" if passed else "Failed",
                "error_message": (
                    "" if passed else "Test failed (details not available)"
                ),
                "inputs": {},
            }
            for passed in _placeholder_outcomes(placeholders_for)
        ]
    result: dict[str, Any] = {"hidden_tests": hidden_tests}
    if ladder:
        rows, result["locked_count"] = truncate_to_first_failure(
            rows, passed_key="passed"
        )
    result["test_results"] = rows
    return result


def _placeholder_outcomes(variation: "CodeVariation") -> list[bool]:
    """One outcome per counted test, passes first: not which test passed."""
    return [i < variation.tests_passed for i in range(variation.tests_total)]
