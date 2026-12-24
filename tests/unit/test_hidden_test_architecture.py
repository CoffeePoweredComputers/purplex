"""One way for stored test results to reach a student (#165).

``handlers/student_tests.py`` leaves the hidden tests out of a student's
results. A module that reads a stored test's values itself, or calls the
staff-only submission details, bypasses it. These static AST checks over
purplex/ list the modules that may; run with ``pytest -m architecture``.

Known gap: ``.values()`` and ``getattr`` with a string are not detected.
"""

import ast
from pathlib import Path

import pytest

pytestmark = [pytest.mark.unit, pytest.mark.architecture]

PURPLEX = Path(__file__).resolve().parents[2] / "purplex"

# The fields of TestExecution and TestCase that hold a test's values.
VALUE_FIELDS = {
    "input_values",
    "expected_output",
    "actual_output",
    "error_message",
    "error_traceback",
}
# Path -> why it may read them.
VALUE_READERS = {
    "problems_app/handlers/student_tests.py": "the redaction itself",
    "submissions/services.py": "get_submission_details, staff only (below)",
    "problems_app/services/test_case_service.py": "the tests sent to the grader",
    "problems_app/repositories/problem_set_membership_repository.py": (
        "problem payload; filters is_hidden"
    ),
    "problems_app/models/test_case.py": "the model",
    "problems_app/views/admin_views.py": "authoring",
    "problems_app/management/commands/seed_lab_compsci101_courses.py": "seeding",
}

# Submission details hold every test: only staff endpoints may send them.
DETAILS = "get_submission_details"
DETAILS_CALLERS = {
    "problems_app/views/admin_views.py",
    "problems_app/views/instructor_views.py",
}


def value_reads(tree: ast.AST) -> set[str]:
    """The value fields a module reads as attributes."""
    return {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Load)
        and node.attr in VALUE_FIELDS
    }


def calls_details(tree: ast.AST) -> bool:
    return any(
        isinstance(node, ast.Attribute) and node.attr == DETAILS
        for node in ast.walk(tree)
    )


def modules() -> dict[str, ast.AST]:
    return {
        path.relative_to(PURPLEX).as_posix(): ast.parse(path.read_text())
        for path in PURPLEX.rglob("*.py")
        if not {"migrations", "node_modules"} & set(path.parts)
    }


def test_only_listed_modules_read_a_tests_values():
    readers = {path for path, tree in modules().items() if value_reads(tree)}
    assert readers - set(VALUE_READERS) == set(), (
        "Build student results with handlers/student_tests.py; it leaves hidden "
        "tests out."
    )
    assert set(VALUE_READERS) - readers == set(), "Stale entries in VALUE_READERS"


def test_only_staff_views_send_submission_details():
    callers = {path for path, tree in modules().items() if calls_details(tree)}
    assert callers == DETAILS_CALLERS


@pytest.mark.parametrize("field", sorted(VALUE_FIELDS))
def test_the_check_finds_a_read(field):
    assert value_reads(ast.parse(f"row = {{'x': te.{field}}}")) == {field}
    assert value_reads(ast.parse(f"te.{field} = 1")) == set()
