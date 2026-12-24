"""Which failed Python runs are marked as stopped in the real sandbox (#165).

All tests of a Python run share one process. When it ends early, its output is
every test's error, so it is marked: students then see a fixed text instead of
output that may hold a hidden test's input (handlers/student_tests.py).
"""

import pytest

from purplex.problems_app.services.test_grading import RUN_STOPPED_ERROR_TYPE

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


def test_code_that_does_not_load_keeps_its_traceback(docker_oracle):
    rows = run(docker_oracle, "limit = undefined_name\ndef f(a):\n    return a")
    assert all("NameError" in row["error"] for row in rows)
    assert all("error_type" not in row for row in rows)
    assert str(HIDDEN_INPUT) not in str([row["error"] for row in rows])


def test_an_exception_is_that_tests_own_error(docker_oracle):
    visible, hidden = run(
        docker_oracle,
        "def f(a):\n    if a > 1:\n        raise ValueError(a)\n    return a",
    )
    assert visible["isSuccessful"] is True and not visible["error"]
    assert str(HIDDEN_INPUT) in hidden["error"]
