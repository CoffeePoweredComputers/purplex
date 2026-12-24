"""Which failed runs are marked as stopped in the real sandbox (#165).

All tests of a Python or Java run share one process. When it ends early, its
output is the error of tests that did not cause it, so those are marked:
students then see a fixed text instead of output that may hold a hidden test's
input (handlers/student_tests.py). C runs each test in its own process.
"""

import pytest

from purplex.problems_app.services.test_grading import (
    RUN_STOPPED_ERROR_TYPE,
    load_error,
)

pytestmark = [pytest.mark.docker_sandbox]

HIDDEN_INPUT = 987654
CASES = [
    {"inputs": [1], "expected_output": 1},
    {"inputs": [HIDDEN_INPUT], "expected_output": HIDDEN_INPUT},
]


def run(service, code):
    result = service.test_solution(code, "f", CASES)
    assert result["success"] is False
    return result["results"]


@pytest.mark.parametrize(
    "code",
    [
        "def f(a):\n    if a > 1:\n        raise SystemExit(f'called with {a}')\n"
        "    return a",
        "def f(a):\n    print('called with', a)\n    if a > 1:\n"
        "        raise KeyboardInterrupt\n    return a",
    ],
    ids=["exit", "interrupt"],
)
def test_a_run_that_ends_in_a_test_is_marked(docker_oracle, code):
    rows = run(docker_oracle, code)
    # The input is in the visible test's error text, too.
    assert all(str(HIDDEN_INPUT) in row["error"] for row in rows)
    assert {row["error_type"] for row in rows} == {RUN_STOPPED_ERROR_TYPE}


@pytest.mark.parametrize("before", ["", "print('hello')\n"], ids=["quiet", "prints"])
@pytest.mark.parametrize(
    ("line", "error"),
    [("limit = undefined_name", "NameError"), ("limit = (", "SyntaxError")],
    ids=["name", "syntax"],
)
def test_code_that_does_not_load_keeps_its_traceback(
    docker_oracle, before, line, error
):
    rows = run(docker_oracle, f"{before}{line}\ndef f(a):\n    return a")
    for row in rows:
        shown = load_error(row["error"])
        assert error in shown
        assert "hello" not in shown.splitlines()
        assert str(HIDDEN_INPUT) not in shown


def test_a_run_that_ends_in_a_test_has_no_load_error(docker_oracle):
    rows = run(
        docker_oracle,
        "def f(a):\n    if a > 1:\n        raise KeyboardInterrupt(a)\n    return a",
    )
    assert all(str(HIDDEN_INPUT) in row["error"] for row in rows)
    assert all(load_error(row["error"]) is None for row in rows)


COMPILED_CASES = [*CASES, {"inputs": [2], "expected_output": 2}]


def run_compiled(service, language, code):
    result = service.test_solution(
        code,
        "f",
        COMPILED_CASES,
        language=language,
        signature="def f(n: int) -> int",
    )
    return result["results"]


def test_java_output_on_a_later_test_is_marked(docker_oracle):
    first, hidden, later = run_compiled(
        docker_oracle,
        "java",
        "public static int f(int n) {\n"
        '    if (n > 1000) { System.out.println("bad input " + n);'
        " Runtime.getRuntime().halt(1); }\n"
        "    return n;\n}",
    )
    assert first["isSuccessful"] is True and "error_type" not in first
    for row in (hidden, later):
        assert row["error"] == f"Exited with status 1: bad input {HIDDEN_INPUT}"
        assert row["error_type"] == RUN_STOPPED_ERROR_TYPE


def test_c_output_stays_on_its_own_test(docker_oracle):
    first, hidden, later = run_compiled(
        docker_oracle,
        "c",
        "int f(int n) {\n"
        '    printf("input %d\\n", n); fflush(stdout);\n'
        "    if (n > 1) exit(1);\n"
        "    return n;\n}",
    )
    assert first["isSuccessful"] is True
    assert hidden["error"] == f"Exited with status 1: input {HIDDEN_INPUT}"
    assert later["error"] == "Exited with status 1: input 2"
    assert "error_type" not in later


def test_an_exception_is_that_tests_own_error(docker_oracle):
    visible, hidden = run(
        docker_oracle,
        "def f(a):\n    if a > 1:\n        raise ValueError(a)\n    return a",
    )
    assert visible["isSuccessful"] is True and not visible["error"]
    assert str(HIDDEN_INPUT) in hidden["error"]
