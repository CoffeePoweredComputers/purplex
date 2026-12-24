"""One way for stored test results to reach a student (#165).

``handlers/student_tests.py`` leaves the hidden tests out of a student's
results. A module that reads a stored test's values itself, or calls the
staff-only submission details, bypasses it. These static AST checks over
purplex/ list the modules that may; run with ``pytest -m architecture``.

Not detected:
- ``.values()``, ``getattr`` or raw SQL naming a field in a string;
- a serializer that gets its model or its fields other than as literals in its
  own ``Meta`` (inherited, computed), or a new use of ``TestCaseSerializer``;
- ``show_hidden`` passed as ``**kwargs``;
- anything a listed module does: the lists say who may, not that it is right.
"""

import ast
from pathlib import Path

import pytest

pytestmark = [pytest.mark.unit, pytest.mark.architecture]

PURPLEX = Path(__file__).resolve().parents[2] / "purplex"

# The fields of TestExecution and TestCase that hold a test's values.
VALUE_FIELDS = {
    "inputs",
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
    "problems_app/repositories/test_case_repository.py": (
        "get_first_visible_sample_inputs: inputs of a sample that is not hidden, "
        "never an expected value (#170); with_kept_values: authoring, puts stored "
        "values back into the test cases being saved (#328)"
    ),
    "problems_app/models/test_case.py": "the model",
    "problems_app/views/admin_views.py": "authoring",
    "problems_app/management/commands/seed_lab_compsci101_courses.py": "seeding",
    "problems_app/management/commands/oracle_parity_check.py": "a developer's check",
}

# Who may ask for hidden tests: each asks CourseService.sees_hidden_tests.
# The handlers only pass the flag on.
SHOW_HIDDEN_CALLERS = {
    "problems_app/services/progress_service.py",
    "problems_app/tasks/pipeline.py",
    "problems_app/views/submission_views.py",
}
HANDLERS = "problems_app/handlers/"

# Serializers of a test that name a value field, or all fields.
TEST_MODELS = {"TestCase", "TestExecution"}
VALUE_SERIALIZERS = {
    # Authoring; StudentProblemSerializer gives it the visible tests only.
    ("problems_app/serializers.py", "TestCaseSerializer"),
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


def passes_show_hidden(tree: ast.AST) -> bool:
    return any(
        isinstance(node, ast.keyword) and node.arg == "show_hidden"
        for node in ast.walk(tree)
    )


def value_serializers(tree: ast.AST) -> set[str]:
    """Serializers over a test model that send its values.

    A ``Meta`` counts unless its ``fields`` is a literal without value fields.
    """
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef) or not any(
            "Serializer" in ast.unparse(base) for base in node.bases
        ):
            continue
        for meta in node.body:
            if not isinstance(meta, ast.ClassDef) or meta.name != "Meta":
                continue
            options = {
                target.id: item.value
                for item in meta.body
                if isinstance(item, ast.Assign)
                for target in item.targets
                if isinstance(target, ast.Name)
            }
            model = options.get("model")
            if model is None or ast.unparse(model).split(".")[-1] not in TEST_MODELS:
                continue
            fields = options.get("fields")
            if not isinstance(fields, (ast.List, ast.Tuple)) or VALUE_FIELDS & {
                getattr(item, "value", None) for item in fields.elts
            }:
                found.add(node.name)
    return found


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


def test_only_listed_modules_ask_for_hidden_tests():
    callers = {
        path
        for path, tree in modules().items()
        if passes_show_hidden(tree) and not path.startswith(HANDLERS)
    }
    assert callers == SHOW_HIDDEN_CALLERS


def test_only_listed_serializers_send_a_tests_values():
    found = {
        (path, name)
        for path, tree in modules().items()
        for name in value_serializers(tree)
    }
    assert found == VALUE_SERIALIZERS


@pytest.mark.parametrize(
    ("fields", "found"),
    [
        ('["id", "input_values"]', True),
        ('("actual_output",)', True),
        ('"__all__"', True),
        ('["id", "passed"]', False),
    ],
)
def test_the_check_finds_a_serializer(fields, found):
    tree = ast.parse(
        "class RowSerializer(serializers.ModelSerializer):\n"
        "    class Meta:\n"
        "        model = models.TestExecution\n"
        f"        fields = {fields}\n"
    )
    assert value_serializers(tree) == ({"RowSerializer"} if found else set())


def test_the_check_finds_show_hidden():
    assert passes_show_hidden(ast.parse("h.serialize_result(s, show_hidden=True)"))
    assert not passes_show_hidden(ast.parse("h.serialize_result(s)"))


@pytest.mark.parametrize("field", sorted(VALUE_FIELDS))
def test_the_check_finds_a_read(field):
    assert value_reads(ast.parse(f"row = {{'x': te.{field}}}")) == {field}
    assert value_reads(ast.parse(f"te.{field} = 1")) == set()
