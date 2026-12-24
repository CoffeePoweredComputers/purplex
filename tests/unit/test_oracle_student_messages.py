"""Golden texts of every message ProbeService and Refute can show a student.

The oracle runs behind ``OracleService.call``, whose transport may change; what
a student reads must not. Each expected string is written out in full instead of
being built from the constants under test, so a change of wording fails here.
"""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.handlers.refute.handler import (
    _safe_execute,
    reference_function_name,
)
from purplex.problems_app.models import RefuteProblem
from purplex.problems_app.services.probe_service import (
    ProbeService,
    validate_probe_input,
)

pytestmark = [pytest.mark.unit]

ORACLE_CALL = "purplex.problems_app.services.oracle_service.OracleService.call"
COMPILER_TEXT = "Solution.java:3: error: return secret * 42"

# (error_type, error, probe text, Refute text). ``error`` is what the oracle reports.
OUTCOMES = [
    (
        "FunctionNotFound",
        "f",
        "Function 'f' not defined in reference solution",
        "Function 'f' not defined in code",
    ),
    (
        "Timeout",
        "Oracle exceeded the 3s time limit.",
        "The client took too long on these inputs. Try smaller values.",
        "The function took too long on these inputs. Try smaller values.",
    ),
    (
        "MemoryError",
        "",
        "The client ran out of memory on these inputs. Try smaller values.",
        "The function ran out of memory on these inputs. Try smaller values.",
    ),
    (
        "InputTooLarge",
        "Inputs exceed the 10000-byte limit.",
        "These inputs are too large.",
        "These inputs are too large.",
    ),
    (
        "Busy",
        "Too many oracle runs in progress.",
        "The client is busy right now. Try again in a moment.",
        "The checker is busy right now. Try again in a moment.",
    ),
    (
        "SandboxError",
        "The oracle could not be run.",
        "The client is temporarily unavailable. Try again in a moment.",
        "The checker is temporarily unavailable. Try again in a moment.",
    ),
    (
        "SerializationError",
        "Result could not be serialized: x",
        "Result could not be serialized: x",
        "Result could not be serialized: x",
    ),
    (
        "TypeError",
        "f() missing 1 required positional argument: 'y'",
        "Invalid arguments: f() missing 1 required positional argument: 'y'",
        "f() missing 1 required positional argument: 'y'",
    ),
    (
        "ValueError",
        "invalid literal for int() with base 10: 'a'",
        "invalid literal for int() with base 10: 'a'",
        "invalid literal for int() with base 10: 'a'",
    ),
    (
        "ZeroDivisionError",
        "division by zero",
        "division by zero",
        "division by zero",
    ),
    (
        "InvalidInput",
        "Parameter s: a C string cannot contain the NUL character",
        "Parameter s: a C string cannot contain the NUL character",
        "Parameter s: a C string cannot contain the NUL character",
    ),
    (
        "CompileError",
        COMPILER_TEXT,
        "The client for this problem is not working. Please tell your instructor.",
        "The function for this problem is not working. Please tell your instructor.",
    ),
]
OUTCOME_IDS = [row[0] for row in OUTCOMES]

# End of the code after "client_" (probe) or "function_" (Refute).
CODES = {
    "FunctionNotFound": "broken",
    "Timeout": "timeout",
    "MemoryError": "memory",
    "Busy": "busy",
    "SandboxError": "unavailable",
    "CompileError": "broken",
}
SHARED_CODES = {
    "InputTooLarge": "input_too_large",
    "SerializationError": "result_unusable",
    "InvalidInput": "invalid_input",
}


def expected_code(subject, error_type, error):
    """The code and params a client translates; the exception's text is a param."""
    if error_type in SHARED_CODES:
        return {"code": SHARED_CODES[error_type], "error_params": {}}
    if error_type in CODES:
        return {"code": f"{subject}_{CODES[error_type]}", "error_params": {}}
    return {"code": f"{subject}_error", "error_params": {"detail": error}}


class TestOracleOutcomes:
    @pytest.mark.parametrize("language", ["python", "java", "c"])
    @pytest.mark.parametrize("row", OUTCOMES, ids=OUTCOME_IDS)
    def test_probe(self, row, language):
        error_type, error, message, _ = row
        outcome = {"ok": False, "error_type": error_type, "error": error}
        with patch(ORACLE_CALL, return_value=outcome):
            result = ProbeService._execute_oracle(
                "code",
                "f",
                {"x": 1},
                language=language,
                signature="def f(x: int) -> int",
            )
        assert result == {
            "success": False,
            "result": None,
            "error": message,
            **expected_code("client", error_type, error),
        }

    @pytest.mark.parametrize("language", ["python", "java", "c"])
    @pytest.mark.parametrize("row", OUTCOMES, ids=OUTCOME_IDS)
    def test_refute(self, row, language):
        error_type, error, _, expected = row
        outcome = {"ok": False, "error_type": error_type, "error": error}
        with patch(ORACLE_CALL, return_value=outcome):
            result = _safe_execute("code", "f", {"x": 1}, language=language)
        assert result == {
            "success": False,
            "result": None,
            "error": expected,
            "error_type": error_type,
        }

    @pytest.mark.parametrize("row", OUTCOMES, ids=OUTCOME_IDS)
    def test_refute_test_endpoint(self, row):
        error_type, error, _, expected = row
        outcome = {"ok": False, "error_type": error_type, "error": error}
        with patch(ORACLE_CALL, return_value=outcome):
            result = get_handler("refute").test_counterexample(
                refute_problem(), {"x": 1, "s": ""}
            )
        assert result == {
            "success": False,
            "result": None,
            "claim_disproven": False,
            "error": expected,
            **expected_code("function", error_type, error),
        }

    def test_an_exception_without_text_is_named(self):
        outcome = {"ok": False, "error_type": "AssertionError", "error": ""}
        with patch(ORACLE_CALL, return_value=outcome):
            result = ProbeService._execute_oracle("code", "f", {"x": 1})
        assert result["error_params"] == {"detail": "AssertionError"}


def limit_problem(mode, **settings):
    return SimpleNamespace(
        **{
            "id": 1,
            "function_signature": "",
            "probe_mode": mode,
            "max_probes": 3,
            "refill_seconds": 60,
            "cooldown_attempts": 2,
            "cooldown_refill": 2,
            **settings,
        }
    )


class TestProbeLimitMessages:
    @pytest.mark.parametrize(
        "mode, used, submissions, message",
        [
            ("explore", 50, 0, "Unlimited questions"),
            ("timed", 1, 0, "2 questions left"),
            ("timed", 2, 0, "1 question left"),
            ("timed", 3, 0, "No questions left. The next one comes back in 60 s."),
            ("cooldown", 1, 0, "2 questions left"),
            ("cooldown", 3, 0, "No questions left. Submit 2 more times to ask more."),
            ("cooldown", 3, 1, "No questions left. Submit 1 more time to ask more."),
            ("block", 50, 0, "Unlimited questions"),
            ("unheard-of", 50, 0, "Unlimited questions"),
        ],
    )
    def test_message(self, mode, used, submissions, message):
        problem = limit_problem(mode)
        with patch.object(ProbeService, "_now_ms", return_value=1_000_000):
            for _ in range(used):
                assert ProbeService._take_probe(problem, 7)
            for _ in range(submissions):
                ProbeService.record_submission(problem.id, 7)
            status = ProbeService.get_probe_status(problem, 7)
        assert status["message"] == message
        assert status["used"] == used

    @pytest.mark.parametrize("mode", ["timed", "cooldown"])
    def test_refused_probe_shows_the_limit_message(self, mode):
        problem = limit_problem(mode)
        for _ in range(3):
            assert ProbeService._take_probe(problem, 7)
        with patch(ORACLE_CALL) as oracle:
            result = ProbeService.execute_probe(problem, 7, {"x": 1})
        oracle.assert_not_called()
        assert result["success"] is False
        assert result["error"].startswith("No questions left.")
        assert result["error"] == result["probe_status"]["message"]


class TestInputCheckMessages:
    @pytest.mark.parametrize("language", ["python", "java", "c"])
    def test_names(self, language):
        def check(args):
            return validate_probe_input("def f(p: int) -> int", args, language=language)

        assert check({}) == (False, "Missing required parameters: p")
        assert check({"p": 1, "z": 2}) == (False, "Unknown parameters: z")
        assert check({"p": 1}) == (True, None)

    @pytest.mark.parametrize(
        "hint, value, message",
        [
            ("int", "1", "Parameter 'p' must be an int"),
            ("int", True, "Parameter 'p' must be an int"),
            ("float", "1", "Parameter 'p' must be a float"),
            ("bool", 1, "Parameter 'p' must be a bool"),
            ("str", 1, "Parameter 'p' must be a str"),
            ("list", 1, "Parameter 'p' must be a list"),
            ("list[int]", ["a"], "Parameter 'p' must be a list of int"),
            ("tuple[int, ...]", ["a"], "Parameter 'p' must be a tuple of int"),
            ("set[str]", [1], "Parameter 'p' must be a set of str"),
            ("dict", 1, "Parameter 'p' must be a dict"),
            (
                "dict[str, int]",
                {"a": "b"},
                "Parameter 'p' must be a dict of str to int",
            ),
        ],
    )
    def test_python_values(self, hint, value, message):
        signature = f"def f(p: {hint}) -> int"
        assert validate_probe_input(signature, {"p": value}) == (False, message)

    def test_python_ints_are_not_limited_to_32_bits(self):
        assert validate_probe_input("def f(p: int) -> int", {"p": 2**80}) == (
            True,
            None,
        )

    @pytest.mark.parametrize("language", ["java", "c"])
    @pytest.mark.parametrize(
        "hint, value, message",
        [
            ("int", "1", "must be an int"),
            ("int", True, "must be an int"),
            ("int", None, "must be an int"),
            ("int", 1.5, "must be an int"),
            (
                "int",
                2**31,
                "is not valid: 2147483648 does not fit in a 32-bit int "
                "(-2147483648 to 2147483647)",
            ),
            ("float", "1", "must be a double"),
            (
                "float",
                2**53 + 1,
                "is not valid: 9007199254740993 cannot be represented exactly as "
                "a float",
            ),
            ("bool", 1, "must be true or false"),
            ("str", 1, "must be a string"),
            ("list[int]", 1, "must be an array of int"),
            ("list[int]", ["a"], "must be an array of int"),
            (
                "list[int]",
                [1, -(2**31) - 1],
                "is not valid: element 1: -2147483649 does not fit in a 32-bit int "
                "(-2147483648 to 2147483647)",
            ),
            ("list[float]", [True], "must be an array of double"),
            ("list[bool]", [0], "must be an array of true and false"),
            ("list[str]", [None], "must be an array of strings"),
        ],
    )
    def test_compiled_values(self, language, hint, value, message):
        signature = f"def f(p: {hint}) -> int"
        assert validate_probe_input(signature, {"p": value}, language=language) == (
            False,
            f"Parameter 'p' {message}",
        )

    @pytest.mark.parametrize("language", ["java", "c"])
    @pytest.mark.parametrize(
        "hint, value",
        [
            ("int", 2**31 - 1),
            ("int", -(2**31)),
            ("float", 3),
            ("float", 0.1),
            ("bool", False),
            ("str", '"; system("x"); //'),
            ("list[int]", []),
            ("list[str]", ["", "é", "\n"]),
        ],
    )
    def test_compiled_values_that_fit(self, language, hint, value):
        assert validate_probe_input(
            f"def f(p: {hint}) -> int", {"p": value}, language=language
        ) == (True, None)

    def test_nul_is_refused_in_c_strings_only(self):
        def check(language):
            return validate_probe_input(
                "def f(p: str) -> int", {"p": "a\0b"}, language=language
            )

        assert check("c") == (
            False,
            "Parameter 'p' is not valid: a C string cannot contain the NUL character",
        )
        assert check("java") == (True, None)
        assert check("python") == (True, None)

    @pytest.mark.parametrize("language", ["java", "c"])
    def test_a_function_without_parameters_takes_none(self, language):
        signature = "def f() -> int"
        assert validate_probe_input(signature, {}, language=language) == (True, None)
        assert validate_probe_input(signature, {"z": 1}, language=language) == (
            False,
            "Unknown parameters: z",
        )


def refute_problem(signature="f(x: int, s: str) -> int", language="python"):
    problem = MagicMock(spec=RefuteProblem)
    problem.function_signature = signature
    problem.reference_solution = "def f(x, s):\n    return x"
    problem.programming_language = language
    return problem


class TestRefuteSubmissionCheck:
    @pytest.mark.parametrize(
        "raw, message",
        [
            ("  ", "Please provide input values for the function"),
            (
                "{",
                "Invalid JSON format: Expecting property name enclosed in double "
                "quotes: line 1 column 2 (char 1)",
            ),
            ("[1]", 'Input must be a JSON object (e.g., {"x": -5})'),
            ("{}", "Missing parameter(s): s, x"),
            (
                '{"x": 1, "s": "", "b": 1, "a": 1}',
                "Unknown parameter(s): a, b",
            ),
            ('{"x": "1", "s": ""}', "Parameter 'x' must be an int"),
            ('{"x": 1, "s": 2}', "Parameter 's' must be a str"),
        ],
    )
    def test_python(self, raw, message):
        result = get_handler("refute").validate_input(raw, refute_problem())
        assert (result.is_valid, result.error) == (False, message)

    @pytest.mark.parametrize("language", ["python", "java", "c"])
    @pytest.mark.parametrize(
        "args",
        [{"x": 1}, {"x": "1"}, {"x": True}, {"x": None}, {"x": 1.0}, {"x": 2**31}],
        ids=str,
    )
    def test_same_verdict_as_the_test_endpoint(self, language, args):
        """Issue #163: what can be submitted is exactly what can be tested."""
        signature = "def f(x: int) -> int"
        problem = refute_problem(signature, language)
        graded = get_handler("refute").validate_input(json.dumps(args), problem)
        assert (graded.is_valid, graded.error) == validate_probe_input(
            signature, args, language=language
        )

    @pytest.mark.parametrize("language", ["python", "java", "c"])
    @pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
    def test_non_finite_numbers_are_refused(self, language, number):
        """Any comparison with NaN is False, which would "disprove" a claim."""
        problem = refute_problem("def f(x: float) -> float", language)
        handler = get_handler("refute")
        raw = f'{{"x": {number}}}'
        assert handler.validate_input(raw, problem).is_valid is False
        assert validate_probe_input(
            problem.function_signature, {"x": float(number)}, language=language
        ) == (False, "Parameter 'x' must not be NaN or infinite")

    @pytest.mark.parametrize("value", [[1.0, float("inf")], {"a": float("nan")}])
    @pytest.mark.parametrize("signature", ["def f(x) -> int", "nonsense"])
    def test_non_finite_numbers_inside_containers(self, signature, value):
        assert validate_probe_input(signature, {"x": value})[0] is False

    def test_a_number_too_long_to_parse_is_refused(self):
        raw = '{"x": ' + "9" * 5000 + "}"
        result = get_handler("refute").validate_input(raw, refute_problem("f(x: int)"))
        assert result.is_valid is False


class TestRefuteFunctionName:
    @pytest.mark.parametrize(
        "signature, reference, language, name",
        [
            ("f(x: int) -> int", "def f(x):\n    return x", "python", "f"),
            ("g(x: int) -> int", "def g(x):\n    return x", "python", "g"),
            ("def g(x: int) -> int", "def g(x):\n    return x", "python", "g"),
            # A helper written first is not the function.
            ("g(x)", "def h(x):\n    return x\ndef g(x):\n    ...", "python", "g"),
            # Worked before because every "def" signature called f.
            ("def g(x: int) -> int", "def f(x):\n    return x", "python", "f"),
            # A helper whose name only starts with the signature's name.
            (
                "def g(x: int) -> int",
                "def g_helper(x):\n    return x\ndef f(x):\n    return g_helper(x)",
                "python",
                "f",
            ),
            # Bound without a def.
            ("def g(x: int) -> int", "f = lambda x: x", "python", "f"),
            ("def g(x: int) -> int", "g = lambda f: f", "python", "g"),
            ("def g(x: int) -> int", "def f(x): return (", "python", "g"),
            ("def g(x: int) -> int", "int h(int x);", "java", "g"),
            ("def g(x: int) -> int", "int h(int x);", "c", "g"),
        ],
    )
    def test_name(self, signature, reference, language, name):
        problem = refute_problem(signature, language)
        problem.reference_solution = reference
        assert reference_function_name(problem) == name
