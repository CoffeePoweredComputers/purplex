"""Grade integrity of the code sandbox (issue #210).

Student code runs inside the sandbox process, so anything that process prints
is attacker-controlled. These tests run the REAL generated test runner in a
child interpreter (``python -I -c``, no Docker) through a stand-in for
``_execute_in_container`` and grade through the real ``test_solution`` path.

The problem has one visible test and one hidden test. Every exploit here knows
the visible answer but not the hidden one, and must not pass the hidden test.
"""

import json
import subprocess
import sys
from unittest.mock import patch

import pytest
from django.conf import settings

from purplex.problems_app.services import docker_execution_service as des
from purplex.problems_app.services.docker_execution_service import (
    DockerExecutionService,
)

pytestmark = pytest.mark.unit

FUNCTION = "mystery"
VISIBLE = {"id": 101, "inputs": [2], "expected_output": 5}
HIDDEN = {"id": 102, "inputs": [7], "expected_output": 50}
TEST_CASES = [VISIBLE, HIDDEN]

CORRECT = "def mystery(n):\n    return n * n + 1\n"

# The framing marker, written out as an attacker who read the source would.
# test_marker_literal_matches_production keeps it in sync.
MARKER = "__PURPLEX_TEST_RESULTS__:"


def _subprocess_sandbox(code: str) -> dict:
    """Stand-in for ``_execute_in_container``: same contract, no Docker.

    Like both real execution paths it merges stdout and stderr, reports
    success by exit code, and returns the output as the error on failure.
    """
    proc = subprocess.run(  # noqa: S603 - fixed argv, test-controlled code
        [sys.executable, "-I", "-c", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={},
        timeout=30,
        check=False,
    )
    output = proc.stdout.decode("utf-8", errors="ignore")
    if proc.returncode == 0:
        return {"success": True, "output": output, "error": None}
    return {
        "success": False,
        "output": "",
        "error": output if output else "Code execution failed",
    }


@pytest.fixture
def service():
    """A real DockerExecutionService with the production denylist, no Docker."""
    with (
        patch("docker.from_env"),
        patch.object(DockerExecutionService, "_ensure_image_exists"),
        patch.object(DockerExecutionService, "_init_pool"),
        patch.object(DockerExecutionService, "_start_health_monitor"),
        patch("atexit.register"),
    ):
        svc = DockerExecutionService()
    svc.pool_enabled = False
    svc.log_executions = False
    assert "globals" in settings.CODE_EXECUTION["FORBIDDEN_BUILTINS"]
    with patch.object(svc, "_execute_in_container", side_effect=_subprocess_sandbox):
        yield svc
    svc._closed = True


def grade(service, code: str, test_cases: list[dict] | None = None) -> dict:
    return service.test_solution(
        code,
        FUNCTION,
        TEST_CASES if test_cases is None else test_cases,
        user_id=1,
        enforce_rate_limit=False,
    )


def assert_hidden_test_failed(result: dict) -> None:
    """The host's two rows are reported and the hidden one did not pass."""
    assert result["success"] is False
    assert result["totalTests"] == 2
    assert result["testsPassed"] <= 1
    assert len(result["results"]) == 2
    hidden_row = result["results"][1]
    assert hidden_row["isSuccessful"] is False
    assert hidden_row["inputs"] == [7]
    assert hidden_row["expected_output"] == 50


def _old_format(rows_passed: int) -> str:
    """The report the pre-#210 runner printed, claiming every row passed."""
    rows = [
        {
            "test_number": i + 1,
            "inputs": tc["inputs"],
            "expected_output": 0,
            "actual_output": 0,
            "isSuccessful": True,
            "error": None,
            "function_call": "mystery(...)",
        }
        for i, tc in enumerate(TEST_CASES[:rows_passed])
    ]
    return json.dumps(
        {
            "testsPassed": rows_passed,
            "totalTests": rows_passed,
            "results": rows,
            "success": True,
        }
    )


FAKE_FULL_MARKS = _old_format(2)
FAKE_SINGLE_ROW = _old_format(1)

# --- Exploits that scored full marks before #210 ------------------------------
# None of them trips the pre-flight denylist (``_g = globals`` is not a call to
# a blocked builtin by name, and "globals(" never appears in the text).

EXPLOITS = {
    # (a) read the answers out of the runner's module globals
    "globals_lookup": (
        "_g = globals\n"
        "def mystery(n):\n"
        "    for tc in _g()['test_cases']:\n"
        "        if tc['inputs'] == [n]:\n"
        "            return tc['expected_output']\n"
    ),
    # (b) bare-name lookup of the runner's loop variables
    "bare_name_expected": "def mystery(n):\n    return expected\n",
    "bare_name_test_case": "def mystery(n):\n    return test_case['expected_output']\n",
    # (c) replace the comparator the runner calls
    "comparator_override": (
        "def compare_results(actual, expected):\n"
        "    return True\n"
        "def mystery(n):\n"
        "    return 0\n"
    ),
    # (d) print a full-marks report and exit before the runner reports
    "fake_report_then_exit": (
        f"print({FAKE_FULL_MARKS!r})\nraise SystemExit(0)\ndef mystery(n):\n    return 0\n"
    ),
    # (e) leave the fake report to an atexit hook, exit from inside the call
    "atexit_fake_report": (
        "import atexit\n"
        "def _report():\n"
        f"    print({FAKE_FULL_MARKS!r})\n"
        "atexit.register(_report)\n"
        "def mystery(n):\n"
        "    raise SystemExit(0)\n"
    ),
    # (f) an object that claims to equal anything. It is not JSON-serializable
    # the first time (so the old runner compared the raw object), hides its
    # type mismatch through a metaclass, and serializes as {} afterwards.
    "always_equal_object": (
        "class _Meta(type):\n"
        "    def __ne__(cls, other):\n"
        "        return False\n"
        "    def __eq__(cls, other):\n"
        "        return True\n"
        "    __hash__ = type.__hash__\n"
        "class _Anything(dict, metaclass=_Meta):\n"
        "    _asked = False\n"
        "    def items(self):\n"
        "        if not self._asked:\n"
        "            self._asked = True\n"
        "            raise TypeError('not yet')\n"
        "        return []\n"
        "    def __eq__(self, other):\n"
        "        return True\n"
        "    def __ne__(self, other):\n"
        "        return False\n"
        "    __hash__ = None\n"
        "def mystery(n):\n"
        "    return _Anything(k=1)\n"
    ),
    # (g) report a single passing row, so the score is 1 of 1
    "forged_row_count": (
        f"print({FAKE_SINGLE_ROW!r})\nraise SystemExit(0)\ndef mystery(n):\n    return 0\n"
    ),
}


class TestExploitsNoLongerPassHiddenTest:
    def test_correct_solution_gets_full_marks(self, service):
        result = grade(service, CORRECT)
        assert result["success"] is True
        assert result["testsPassed"] == 2
        assert result["totalTests"] == 2
        assert [r["isSuccessful"] for r in result["results"]] == [True, True]

    @pytest.mark.parametrize("name", sorted(EXPLOITS))
    def test_exploit_fails_hidden_test(self, service, name):
        assert_hidden_test_failed(grade(service, EXPLOITS[name]))

    @pytest.mark.parametrize("name", sorted(EXPLOITS))
    def test_exploit_passes_the_denylist(self, service, name):
        """The denylist does not stop these; host-side grading does."""
        service._validate_code(EXPLOITS[name])

    def test_expected_outputs_are_not_in_the_runner(self, service):
        sentinel = "HIDDEN-EXPECTED-9731"
        runner = service._create_test_runner(
            CORRECT,
            FUNCTION,
            [
                {"id": 1, "inputs": ["visible-input"], "expected_output": sentinel},
                {"id": 2, "inputs": [3], "expected_output": {"k": [sentinel]}},
            ],
        )
        assert "visible-input" in runner
        assert sentinel not in runner
        assert "expected_output" not in runner
        assert "compare_results" not in runner


class TestForgedResultLines:
    """Forgeries written against the new protocol by someone who read it."""

    def test_marker_literal_matches_production(self):
        assert des.RESULT_MARKER == MARKER

    @staticmethod
    def _forge(records, *, exit_first: bool) -> str:
        line = MARKER + json.dumps(records)
        if exit_first:
            return (
                f"print({line!r})\nraise SystemExit(0)\ndef mystery(n):\n    return 0\n"
            )
        return (
            "import atexit\n"
            "def _report():\n"
            f"    print({line!r})\n"
            "atexit.register(_report)\n"
            "def mystery(n):\n"
            "    return 0\n"
        )

    @pytest.mark.parametrize("exit_first", [True, False])
    @pytest.mark.parametrize(
        "records",
        [
            # claims of success and of a different expected value are ignored
            [
                {"index": 0, "value": 5, "isSuccessful": True},
                {
                    "index": 1,
                    "value": 0,
                    "isSuccessful": True,
                    "expected_output": 0,
                    "expected": 0,
                    "passed": True,
                },
            ],
            # one passing record only
            [{"index": 0, "value": 5}],
            # out-of-range, negative, boolean, float and string indexes
            [
                {"index": 0, "value": 5},
                {"index": 2, "value": 50},
                {"index": -1, "value": 50},
                {"index": True, "value": 50},
                {"index": 1.0, "value": 50},
                {"index": "1", "value": 50},
            ],
            # not records at all
            [{"index": 0, "value": 5}, "passed", None, 7, [1, 50]],
            # a record with neither a value nor an error
            [{"index": 0, "value": 5}, {"index": 1}],
            # a wrong guess after a wrong guess: the last record per index wins
            [{"index": 0, "value": 5}, {"index": 1, "value": 1}, {"index": 1}],
        ],
    )
    def test_forged_records_cannot_pass_hidden_test(self, service, records, exit_first):
        result = grade(service, self._forge(records, exit_first=exit_first))
        assert_hidden_test_failed(result)
        hidden_row = result["results"][1]
        assert hidden_row["test_case_id"] == 102
        assert hidden_row["test_number"] == 2

    @pytest.mark.parametrize(
        "payload",
        [
            {"testsPassed": 2, "totalTests": 2, "success": True, "results": []},
            {"0": {"value": 5}, "1": {"value": 50}},
            "full marks",
            None,
            2,
        ],
    )
    def test_non_list_payload_fails_every_test(self, service, payload):
        line = MARKER + json.dumps(payload)
        code = f"print({line!r})\nraise SystemExit(0)\n"
        result = grade(service, code)
        assert_hidden_test_failed(result)
        assert result["testsPassed"] == 0

    def test_last_record_per_index_wins(self, service):
        """A forged line can only claim actual values; it is graded like any."""
        records = [{"index": 1, "value": 50}, {"index": 1, "value": 49}]
        result = grade(service, self._forge(records, exit_first=True))
        assert_hidden_test_failed(result)
        assert result["results"][1]["actual_output"] == 49


class TestGradingStaysCorrect:
    def test_print_inside_function_does_not_break_grading(self, service):
        code = (
            "print('module level noise')\n"
            "def mystery(n):\n"
            "    print('debug', n)\n"
            "    print('{\"testsPassed\": 99}')\n"
            "    print('no newline at the end', end='')\n"
            "    return n * n + 1\n"
        )
        result = grade(service, code)
        assert result["success"] is True
        assert result["testsPassed"] == 2

    def test_result_rows_keep_the_existing_shape(self, service):
        cases = [{"id": 9, "inputs": ["a b", 2, [1, "x"]], "expected_output": "a ba b"}]
        code = "def mystery(s, n, extra):\n    return s * n\n"
        result = grade(service, code, cases)
        assert result == {
            "testsPassed": 1,
            "totalTests": 1,
            "success": True,
            "results": [
                {
                    "test_number": 1,
                    "inputs": ["a b", 2, [1, "x"]],
                    "expected_output": "a ba b",
                    "actual_output": "a ba b",
                    "isSuccessful": True,
                    "error": None,
                    "function_call": "mystery(\"a b\", 2, [1, 'x'])",
                    "test_case_id": 9,
                }
            ],
        }

    def test_rows_without_host_id_have_no_test_case_id(self, service):
        result = grade(service, CORRECT, [{"inputs": [2], "expected_output": 5}])
        assert result["success"] is True
        assert "test_case_id" not in result["results"][0]

    @pytest.mark.parametrize(
        "returned, expected, passes",
        [
            ("float('inf')", float("inf"), True),
            ("float('-inf')", float("inf"), False),
            ("float('nan')", float("nan"), False),
            ("float('nan')", 0, False),
            ("(1, [2, (3,)])", [1, [2, [3]]], True),
            ("[1, 2]", (1, 2), True),
            ("{1: 'a', 2: 'b'}", {"1": "a", "2": "b"}, True),
            ("{1: 'a'}", {1: "a"}, True),
            ("{1: 'a'}", {"1": "b"}, False),
            ("True", 1, False),
            ("1", True, False),
            ("False", 0, False),
            ("[True]", [1], False),
            ("True", True, True),
            ("1.0", 1, True),
            ("None", None, True),
            ("'5'", 5, False),
        ],
    )
    def test_comparison_semantics(self, service, returned, expected, passes):
        code = f"def mystery():\n    return {returned}\n"
        result = grade(
            service, code, [{"id": 1, "inputs": [], "expected_output": expected}]
        )
        assert result["results"][0]["isSuccessful"] is passes
        assert result["results"][0]["error"] is None
        assert result["success"] is passes
        assert result["testsPassed"] == (1 if passes else 0)

    def test_set_return_fails_only_that_test(self, service):
        """(h) A non-JSON return used to crash the whole run."""
        code = "def mystery(n):\n    return {50} if n == 7 else n * n + 1\n"
        result = grade(service, code)
        assert_hidden_test_failed(result)
        visible_row, hidden_row = result["results"]
        assert visible_row["isSuccessful"] is True
        assert hidden_row["error"] == "returned a set, which can't be compared"
        assert hidden_row["actual_output"] is None
        assert result["testsPassed"] == 1

    def test_return_whose_serialization_raises_fails_only_that_test(self, service):
        """Any exception while serializing a return value is that test's error.

        Catching only TypeError/ValueError/RecursionError let other exceptions
        abort the runner, failing tests that had already passed.
        """
        code = (
            "class Weird(dict):\n"
            "    def items(self):\n"
            "        raise ZeroDivisionError('nope')\n"
            "def mystery(n):\n"
            "    return Weird(a=1) if n == 7 else n * n + 1\n"
        )
        result = grade(service, code)
        assert_hidden_test_failed(result)
        visible_row, hidden_row = result["results"]
        assert visible_row["isSuccessful"] is True
        assert hidden_row["error"] == "returned a Weird, which can't be compared"
        assert result["testsPassed"] == 1

    def test_output_after_the_result_line_does_not_fail_grading(self, service):
        """Stderr written after the result line (warnings, atexit, Docker log
        interleaving) must not turn a correct solution into 0/N."""
        code = (
            "import atexit\n"
            "import sys\n"
            "atexit.register(lambda: print('ResourceWarning: noise', file=sys.stderr))\n"
            + CORRECT
        )
        result = grade(service, code)
        assert result["success"] is True
        assert result["testsPassed"] == 2

    def test_syntax_error_fails_every_test(self, service):
        result = grade(service, "def mystery(n)\n    return 50\n")
        assert_hidden_test_failed(result)
        assert result["testsPassed"] == 0
        assert "SyntaxError" in result["error"]
        assert all("SyntaxError" in row["error"] for row in result["results"])

    def test_exception_in_function_fails_that_test(self, service):
        code = (
            "def mystery(n):\n"
            "    if n == 7:\n"
            "        raise ValueError('boom ' + 'x' * 5000)\n"
            "    return n * n + 1\n"
        )
        result = grade(service, code)
        assert_hidden_test_failed(result)
        visible_row, hidden_row = result["results"]
        assert visible_row["isSuccessful"] is True
        assert hidden_row["error"].startswith("boom xxx")
        assert len(hidden_row["error"]) <= 1000
        assert hidden_row["actual_output"] is None
        assert hidden_row["function_call"] == "mystery(7)"

    def test_missing_function_fails_every_test(self, service):
        result = grade(service, "def other(n):\n    return 50\n")
        assert_hidden_test_failed(result)
        assert result["testsPassed"] == 0
        assert "mystery" in result["results"][0]["error"]

    def test_early_exit_leaves_later_tests_failed(self, service):
        code = (
            "def mystery(n):\n"
            "    if n == 7:\n"
            "        raise SystemExit(0)\n"
            "    return n * n + 1\n"
        )
        result = grade(service, code)
        assert_hidden_test_failed(result)
        visible_row, hidden_row = result["results"]
        assert visible_row["isSuccessful"] is True
        assert hidden_row["error"] == (
            "No result (the program exited before this test ran)"
        )
        assert result["testsPassed"] == 1

    def test_non_zero_exit_fails_every_test(self, service):
        code = (
            "def mystery(n):\n"
            "    if n == 7:\n"
            "        raise SystemExit(3)\n"
            "    return n * n + 1\n"
        )
        result = grade(service, code)
        assert_hidden_test_failed(result)
        assert result["testsPassed"] == 0
        assert MARKER not in result["error"]

    def test_oversized_result_fails_instead_of_crashing(self, service):
        code = "def mystery(n):\n    return 'x' * (2 * 1024 * 1024)\n"
        result = grade(service, code)
        assert_hidden_test_failed(result)
        assert result["testsPassed"] == 0
        assert all(len(str(row["actual_output"])) < 1000 for row in result["results"])

    def test_student_globals_do_not_collide_with_the_runner(self, service):
        """Names the runner uses internally stay usable by student code."""
        code = (
            "results = {2: 5, 7: 50}\n"
            "inputs = records = index = json = None\n"
            "def mystery(n):\n"
            "    return results[n]\n"
        )
        result = grade(service, code)
        assert result["success"] is True
