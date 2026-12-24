"""Host-side grading of sandbox runs.

The sandbox runs untrusted code, so nothing it prints can be trusted to say
whether a test passed. The container only reports what each call returned (or
the error it raised). This module, which runs in the worker and never inside
the container, compares those values with the expected outputs and builds the
result rows. The number of rows, their order, inputs, expected values, test
case IDs and the pass/fail verdicts all come from the host's test cases.

Stdlib-only, no Django imports.
"""

import json
import re
from collections.abc import Callable
from typing import Any

# error_type of the rows of a run that stopped early, in any language, when
# their error text may hold what the code printed or an input. It may be another
# test's, so with hidden tests students do not see it (handlers/student_tests.py).
RUN_STOPPED_ERROR_TYPE = "runtime_error"

# A Python traceback that starts in the submitted module itself, down to the
# first line of its exception. Compile-time errors have no header.
_MODULE_TRACEBACK_RE = re.compile(
    r"Traceback \(most recent call last\):\n"
    r'  File "<string>", line \d+, in <module>\n'
    r"(?:[ ].*\n)*\S.*"
)
_COMPILE_ERROR_RE = re.compile(
    r'\s*File "<string>", line \d+\n(?:[ ].*\n)*(?:Syntax|Indentation|Tab)Error: .*'
)

# Error for a test the sandbox reported nothing about.
NO_RESULT_ERROR = "No result (the program exited before this test ran)"


def compare_results(actual: Any, expected: Any) -> bool:
    """
    Type-aware comparison for test results.

    Design principles:
    1. Booleans only equal booleans (prevents False==0, True==1 confusion)
    2. Numbers (int/float) compare by value for flexibility
    3. Lists and tuples are equivalent (JSON doesn't distinguish)
    4. Recursive comparison for nested structures
    """
    # Rule 1: Boolean type strictness
    # Python's bool is a subclass of int, so False==0 and True==1 in Python.
    # For educational testing, we want type-strict comparison.
    actual_is_bool = isinstance(actual, bool)
    expected_is_bool = isinstance(expected, bool)

    if actual_is_bool or expected_is_bool:
        # If either is boolean, both must be boolean AND equal
        return actual_is_bool and expected_is_bool and actual == expected

    # Rule 2: Numeric equivalence (int/float) - after bool check since bool is int subclass
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        return actual == expected

    # Rule 3: String comparison
    if isinstance(actual, str) and isinstance(expected, str):
        return actual == expected

    # Rule 4: List/tuple equivalence (JSON converts tuples to lists)
    if isinstance(actual, (list, tuple)) and isinstance(expected, (list, tuple)):
        if len(actual) != len(expected):
            return False
        return all(
            compare_results(a, e) for a, e in zip(actual, expected, strict=False)
        )

    # Rule 5: Dict comparison (recursive)
    if isinstance(actual, dict) and isinstance(expected, dict):
        if set(actual.keys()) != set(expected.keys()):
            return False
        return all(compare_results(actual[k], expected[k]) for k in actual)

    # Rule 6: None comparison
    if actual is None and expected is None:
        return True

    # Rule 7: Type mismatch for everything else
    if type(actual) is not type(expected):
        return False

    # Rule 8: Direct equality fallback
    return actual == expected


def _json_normalize(value: Any) -> Any:
    """Round-trip through JSON (tuples become lists, dict keys become str).

    The sandbox reports actual values as JSON, so the expected value gets the
    same treatment before the two are compared. A value JSON cannot represent
    is returned unchanged.
    """
    try:
        return json.loads(json.dumps(value))
    except (TypeError, ValueError):
        return value


def format_function_call(
    function_name: str,
    inputs: Any,
    format_value: Callable[[Any], str] | None = None,
) -> str:
    """Render ``name(arg, ...)`` for display: JSON for str args, repr otherwise.

    ``format_value`` writes each argument instead (a compiled language's
    ``Language.format_value``, so a Java call reads ``f(true, {1, 2})``).
    """
    if not isinstance(inputs, (list, tuple)):
        return f"{function_name}(...)"
    if format_value is not None:
        return f"{function_name}({', '.join(format_value(arg) for arg in inputs)})"
    args_str = ", ".join(
        json.dumps(arg) if isinstance(arg, str) else repr(arg) for arg in inputs
    )
    return f"{function_name}({args_str})"


def _passed(actual: Any, expected: Any) -> bool:
    try:
        return compare_results(actual, expected)
    except RecursionError:
        # Absurdly deep nesting reported by the sandbox: not a match.
        return False


def _row(index: int, test_case: dict, function_call: str) -> dict[str, Any]:
    """A failed row built only from the host's test case."""
    row = {
        "test_number": index + 1,
        "inputs": _json_normalize(test_case.get("inputs", [])),
        "expected_output": _json_normalize(test_case.get("expected_output")),
        "actual_output": None,
        "isSuccessful": False,
        "error": None,
        "function_call": function_call,
    }
    if test_case.get("id") is not None:
        row["test_case_id"] = test_case["id"]
    return row


def grade(
    test_cases: list[dict],
    records: dict[int, dict],
    function_name: str,
    format_value: Callable[[Any], str] | None = None,
) -> dict[str, Any]:
    """Grade one sandbox run against the host's test cases.

    Args:
        test_cases: The host's test cases (``inputs``, ``expected_output`` and
            optionally ``id``). They alone decide how many rows there are.
        records: What the sandbox reported, keyed by test index: either
            ``{"value": <JSON-decoded return value>}`` or ``{"error": str}``,
            with ``"stopped": True`` if the text quotes the run's output.
            Untrusted, and only ever used as the actual value or error text.
            An index with no record is a failed row.
        function_name: Name of the tested function, for display.
        format_value: Writes each argument in the displayed call (see
            ``format_function_call``); None keeps the Python format.

    Returns:
        ``{"testsPassed", "totalTests", "success", "results"}``; one result
        row per test case, in test-case order.
    """
    results = []
    passed_count = 0

    for index, test_case in enumerate(test_cases):
        row = _row(
            index,
            test_case,
            format_function_call(
                function_name, test_case.get("inputs", []), format_value
            ),
        )
        record = records.get(index)
        if record is None:
            row["error"] = NO_RESULT_ERROR
        elif "error" in record:
            row["error"] = record["error"]
            if record.get("stopped"):
                row["error_type"] = RUN_STOPPED_ERROR_TYPE
        else:
            row["actual_output"] = record["value"]
            row["isSuccessful"] = _passed(record["value"], row["expected_output"])
            if row["isSuccessful"]:
                passed_count += 1
        results.append(row)

    return {
        "testsPassed": passed_count,
        "totalTests": len(test_cases),
        "results": results,
        "success": passed_count == len(test_cases),
    }


def load_error(output: str) -> str | None:
    """The error that kept Python code from loading, from a stopped run's output.

    Only the final traceback, without anything printed before or after it. It
    cannot hold a test's input, because no test ran: None if it passes through
    the test loop or does not start in the module's own code.
    """
    compile_error = _COMPILE_ERROR_RE.match(output)
    if compile_error:
        return compile_error.group().strip()
    header = output.rfind("Traceback (most recent call last):")
    traceback = _MODULE_TRACEBACK_RE.match(output, header) if header >= 0 else None
    if traceback is None or "_purplex_run_tests" in traceback.group():
        return None
    return traceback.group()


def failed_run(
    test_cases: list[dict],
    function_name: str,
    error: str,
    row_error: str,
    row_error_type: str | None = None,
) -> dict[str, Any]:
    """The result for a run that produced nothing gradable: every test fails.

    ``row_error_type`` is stored with each row (``TestExecution.error_type``);
    see ``RUN_STOPPED_ERROR_TYPE``.
    """
    results = []
    for index, test_case in enumerate(test_cases):
        row = _row(index, test_case, f"{function_name}(...)")
        row["error"] = row_error
        if row_error_type is not None:
            row["error_type"] = row_error_type
        results.append(row)
    return {
        "error": error,
        "testsPassed": 0,
        "totalTests": len(test_cases),
        "results": results,
        "success": False,
    }
