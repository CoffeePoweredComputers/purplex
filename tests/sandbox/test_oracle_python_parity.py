"""Python oracles: the docker transport against the process transport.

Both transports run the same child script, so for every reference function and
input here the two outcome dicts must be equal, Python types included. Most
cases also state the outcome, so a change that breaks both transports the same
way fails too.

These tests start real containers (see test_java_sandbox.py for how such tests
are selected). An outcome can carry an exception's text, which differs between
Python versions, so they need pytest to run on the sandbox image's version
(3.11, as in CI) and skip otherwise; CI fails on a skip.
"""

import io
import resource
import sys
import time
from unittest.mock import patch

import pytest
from django.core.management import call_command

from purplex.problems_app.management.commands.oracle_parity_check import canonical
from purplex.problems_app.services import oracle_sandbox, oracle_service
from purplex.problems_app.services.docker_execution_service import MAX_ARG_BYTES
from purplex.problems_app.services.oracle_service import OracleService
from tests.factories import (
    ProbeableCodeProblemFactory,
    RefuteProblemFactory,
    TestCaseFactory,
)

pytestmark = pytest.mark.docker_sandbox

LIMITS = {"timeout_s": 10, "cpu_s": 5, "memory_mb": 256, "max_input_bytes": 10_000}


@pytest.fixture(scope="module")
def same_python(docker_oracle):
    ended = docker_oracle.run_python_child(
        "import sys; print(*sys.version_info[:2])", [], "", timeout=10
    )
    if ended.stdout.split() != [str(part) for part in sys.version_info[:2]]:
        pytest.skip(
            f"pytest runs on Python {sys.version_info[:2]}, the sandbox on "
            f"{ended.stdout.strip()}: exception texts are not comparable"
        )


def both(code, args=None, function_name="f", **limits):
    """The outcome of a call, after checking that both transports agree."""
    limits = {**LIMITS, **limits}
    outcomes = [
        oracle_service.run_python_oracle(
            transport, code, function_name, args or {}, limits
        )
        for transport in ("process", "docker")
    ]
    assert canonical(outcomes[0]) == canonical(outcomes[1])
    return outcomes[1]


def ok(value):
    return {"ok": True, "result": value}


def failed(error_type, error):
    return {"ok": False, "error_type": error_type, "error": error}


NOT_JSON = "Result could not be serialized: "
NOT_FINITE = NOT_JSON + "Out of range float values are not JSON compliant"

RETURNED = {
    "int": ("-7", -7),
    "int-beyond-64-bits": ("2 ** 200", 2**200),
    "bool": ("1 < 2", True),
    "none": ("None", None),
    "float": ("0.1 + 0.2", 0.1 + 0.2),
    "float-integral": ("3.0", 3.0),
    "float-negative-zero": ("-0.0", -0.0),
    "float-smallest": ("5e-324", 5e-324),
    "str": ("'plain'", "plain"),
    "str-empty": ("''", ""),
    "str-unicode": (r"'h\u00e9 \u4f60 \U0001f600'", "h\u00e9 \u4f60 \U0001f600"),
    "str-lone-surrogate": (r"'\ud800'", "\ud800"),
    "str-quotes": (r"""'a"b\'c\\d'""", "a\"b'c\\d"),
    "str-newlines": (r"'a\nb\r\n\tc\x00\u2028\x85'", "a\nb\r\n\tc\0\u2028\x85"),
    "list": ("[1, 2.5, 'x', None, True]", [1, 2.5, "x", None, True]),
    "list-empty": ("[]", []),
    "list-nested": ("[[1], [[2, []]]]", [[1], [[2, []]]]),
    "tuple": ("(1, 'a')", (1, "a")),
    "tuple-empty": ("()", ()),
    "tuple-in-list": ("[(1, 2), [3]]", [(1, 2), [3]]),
    "set": ("{3, 'a', (1, 2)}", {3, "a", (1, 2)}),
    "set-empty": ("set()", set()),
    "frozenset": ("frozenset([1, 2])", frozenset([1, 2])),
    "dict": ("{'a': 1, 'b': [2]}", {"a": 1, "b": [2]}),
    "dict-order": ("{'z': 1, 'a': 2}", {"z": 1, "a": 2}),
    "dict-other-keys": (
        "{1: 'a', (2, 3): {4}, None: 1.5}",
        {1: "a", (2, 3): {4}, None: 1.5},
    ),
    "dict-like-a-wire-tag": (
        "{'__oracle_type__': 'set', 'items': [1]}",
        {"__oracle_type__": "set", "items": [1]},
    ),
    "generator": ("(i * i for i in range(4))", [0, 1, 4, 9]),
    "map": ("map(str, [1, 2])", ["1", "2"]),
    "range": ("range(3)", [0, 1, 2]),
    "dict-keys": ("{'a': 1}.keys()", ["a"]),
    "bytes": ("b'hi'", "hi"),
    "bytes-not-utf8": (r"b'\xff'", "\ufffd"),
    "looks-like-protocol": (
        r"'\n__PURPLEX_CHILD_EXIT__:0 0 \n{\"ok\": true}'",
        '\n__PURPLEX_CHILD_EXIT__:0 0 \n{"ok": true}',
    ),
}

ADD = "def f(a, b=10, *, c=0):\n    return (a, b, c)"

CALLED = {
    "keywords": (ADD, {"b": 1, "a": 2, "c": 3}, ok((2, 1, 3))),
    "defaults": (ADD, {"a": 1}, ok((1, 10, 0))),
    "no-arguments": ("def f():\n    return 1", {}, ok(1)),
    "kwargs": (
        "def f(**kw):\n    return kw",
        {"x": 1, "y": [2]},
        ok({"x": 1, "y": [2]}),
    ),
    "extra": (
        ADD,
        {"a": 1, "z": 2},
        failed("TypeError", "f() got an unexpected keyword argument 'z'"),
    ),
    "missing": (
        ADD,
        {},
        failed("TypeError", "f() missing 1 required positional argument: 'a'"),
    ),
    "positional-only": (
        "def f(a, /):\n    return a",
        {"a": 1},
        failed(
            "TypeError",
            "f() got some positional-only arguments passed as keyword arguments: 'a'",
        ),
    ),
    "argument-types": (
        "def f(a, b, c, d, e, g):\n    return [a, b, c, d, e, g]",
        {"a": 1, "b": 1.0, "c": True, "d": None, "e": "h\u00e9\n\"'", "g": {"k": [1]}},
        ok([1, 1.0, True, None, "h\u00e9\n\"'", {"k": [1]}]),
    ),
    "big-int-argument": ("def f(a):\n    return a + 1", {"a": 2**70}, ok(2**70 + 1)),
    "lambda": ("f = lambda x: x * 2", {"x": 4}, ok(8)),
    "helper": ("def g(x):\n    return x\ndef f(x):\n    return g(x)", {"x": 1}, ok(1)),
    "recursive": (
        "def f(n):\n    return 1 if n < 2 else n * f(n - 1)",
        {"n": 30},
        ok(265252859812191058636308480000000),
    ),
    # Annotations are evaluated: an unknown name in one is an error.
    "annotation": (
        "def f(x: List[int]):\n    return x",
        {"x": [1]},
        failed("NameError", "name 'List' is not defined"),
    ),
}

RAISED = {
    "type-error": (
        "def f(x):\n    return x + 1",
        {"x": "a"},
        failed("TypeError", 'can only concatenate str (not "int") to str'),
    ),
    "value-error": (
        "def f(x):\n    return int(x)",
        {"x": "h\u00e9"},
        failed("ValueError", "invalid literal for int() with base 10: 'h\u00e9'"),
    ),
    "zero-division": (
        "def f(x):\n    return 1 // x",
        {"x": 0},
        failed("ZeroDivisionError", "integer division or modulo by zero"),
    ),
    "index-error": (
        "def f(x):\n    return x[5]",
        {"x": [1]},
        failed("IndexError", "list index out of range"),
    ),
    "key-error": ("def f(x):\n    return x['b']", {"x": {}}, failed("KeyError", "'b'")),
    "attribute-error": (
        "def f(x):\n    return x.nope",
        {"x": 1},
        failed("AttributeError", "'int' object has no attribute 'nope'"),
    ),
    "overflow-error": (
        "def f(x):\n    return 2.0 ** x",
        {"x": 5000},
        failed("OverflowError", "(34, 'Numerical result out of range')"),
    ),
    "assertion-error": (
        "def f(x):\n    assert x, 'must be set'",
        {"x": 0},
        failed("AssertionError", "must be set"),
    ),
    "recursion-error": (
        "def f(x):\n    return f(x)",
        {"x": 0},
        failed("RecursionError", "maximum recursion depth exceeded"),
    ),
    "function-not-found": (
        "def g():\n    return 1",
        {},
        failed("FunctionNotFound", "f"),
    ),
    "not-callable": ("f = 3", {}, failed("TypeError", "'int' object is not callable")),
    "builtin-open": (
        "def f():\n    return open('/etc/passwd').read()",
        {},
        failed("NameError", "name 'open' is not defined"),
    ),
    "builtin-print": (
        "def f():\n    print('x')",
        {},
        failed("NameError", "name 'print' is not defined"),
    ),
    # Exception classes are not in the allowed list either.
    "raise-value-error": (
        "def f():\n    raise ValueError('boom')",
        {},
        failed("NameError", "name 'ValueError' is not defined"),
    ),
    "import": (
        "import os\ndef f():\n    return 1",
        {},
        failed("ImportError", "__import__ not found"),
    ),
    "import-in-function": (
        "def f():\n    import math\n    return math.pi",
        {},
        failed("ImportError", "__import__ not found"),
    ),
    "class": (
        "class A:\n    pass\ndef f():\n    return 1",
        {},
        failed("NameError", "__build_class__ not found"),
    ),
    "syntax-error": (
        "def f(:\n    return 1",
        {},
        failed("SyntaxError", "invalid syntax (<string>, line 1)"),
    ),
}

UNREPORTABLE = {
    "nan": ("float('nan')", NOT_FINITE),
    "inf": ("float('inf')", NOT_FINITE),
    "negative-inf-nested": ("[1, {'a': -float('inf')}]", NOT_FINITE),
    "function": (
        "len",
        NOT_JSON + "Result of type builtin_function_or_method is not JSON serializable",
    ),
    "complex": ("1j", NOT_JSON + "Result of type complex is not JSON serializable"),
    "oversized-str": ("'a' * (1024 * 1024)", "Result is too large."),
    "oversized-list": ("list(range(300000))", "Result is too large."),
    "generator-that-raises": (
        "(1 // i for i in [1, 0])",
        NOT_JSON + "integer division or modulo by zero",
    ),
}


@pytest.mark.usefixtures("same_python")
class TestDifferentialCorpus:
    @pytest.mark.parametrize("case", RETURNED)
    def test_results_keep_value_and_type(self, case):
        expression, expected = RETURNED[case]
        outcome = both(f"def f():\n    return {expression}")
        assert canonical(outcome) == canonical(ok(expected))

    @pytest.mark.parametrize("case", CALLED)
    def test_calls(self, case):
        code, args, expected = CALLED[case]
        assert canonical(both(code, args)) == canonical(expected)

    @pytest.mark.parametrize("case", RAISED)
    def test_errors(self, case):
        code, args, expected = RAISED[case]
        assert both(code, args) == expected

    @pytest.mark.parametrize("case", UNREPORTABLE)
    def test_results_that_cannot_be_reported(self, case):
        expression, message = UNREPORTABLE[case]
        assert both(f"def f():\n    return {expression}") == failed(
            "SerializationError", message
        )

    def test_largest_result(self):
        """A result just under the limit is not cut by the container's output cap."""
        size = oracle_sandbox.MAX_OUTPUT_BYTES - len('{"ok": true, "result": ""}')
        assert both(f"def f():\n    return 'a' * {size}") == ok("a" * size)
        assert both(f"def f():\n    return 'a' * {size + 1}") == failed(
            "SerializationError", "Result is too large."
        )

    def test_recursion_depth_is_the_same(self):
        """A recursive oracle works for exactly as many levels as before."""
        code = (
            "def f(n=0):\n    try:\n        return f(n + 1)\n"
            "    except:\n        return n"
        )
        depth = both(code)["result"]
        assert depth > 900


@pytest.mark.usefixtures("same_python")
class TestLimits:
    LOOP = "def f():\n    while True:\n        pass"

    def test_cpu_timeout(self):
        assert both(self.LOOP, cpu_s=1) == failed(
            "Timeout", "Oracle exceeded its CPU time limit."
        )

    def test_wall_clock_timeout(self):
        assert both(self.LOOP, timeout_s=1) == failed(
            "Timeout", "Oracle exceeded the 1s time limit."
        )

    def test_slow_oracle_within_the_production_limits(self, settings):
        """Work the process transport finishes just under CPU_SECONDS.

        The container has half a CPU, so on the same wall-clock limit it would
        be stopped at 1.5 s of CPU time.
        """
        code = "def f(n):\n    return sum(range(n))"
        limits = oracle_service.oracle_limits()

        def cpu_seconds(n):
            before = resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime
            result = oracle_service.run_python_oracle(
                "process", code, "f", {"n": n}, limits
            )
            assert result["ok"], result
            return resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime - before

        n = 10_000_000
        n = int(n * 1.6 / cpu_seconds(n))
        assert both(code, {"n": n}, **limits) == ok(n * (n - 1) // 2)

    @pytest.mark.parametrize("memory_mb", [128, 256])
    @pytest.mark.parametrize(
        "code",
        [
            "def f():\n    return [0] * (10 ** 9)",
            "def f():\n    x = [0]\n    while True:\n        x = x + x",
        ],
        ids=["at-once", "growing"],
    )
    def test_memory_limit(self, code, memory_mb):
        assert both(code, memory_mb=memory_mb) == failed("MemoryError", "")

    def test_input_too_large(self):
        assert both("def f(x):\n    return 1", {"x": "a" * 10_000}) == failed(
            "InputTooLarge", "Inputs exceed the 10000-byte limit."
        )

    def test_largest_input(self):
        text = "a" * (10_000 - len('{"x": ""}'))
        assert both("def f(x):\n    return len(x)", {"x": text}) == ok(len(text))

    def test_input_that_is_not_json(self):
        assert both("def f(x):\n    return 1", {"x": {1}})["error_type"] == (
            "SerializationError"
        )

    @pytest.mark.parametrize("pool", ["default", "demo"])
    def test_busy_and_the_pools_are_separate(self, pool):
        other = {"default": "demo", "demo": "default"}[pool]
        slots = oracle_sandbox._get_slots(1, pool)
        held = 0
        while slots.acquire(blocking=False):
            held += 1
        try:
            code = "def f():\n    return 1"
            assert both(code, pool=pool, queue_timeout_s=0.05) == failed(
                "Busy", "Too many oracle runs in progress."
            )
            assert both(code, pool=other, queue_timeout_s=0.05) == ok(1)
        finally:
            for _ in range(held):
                slots.release()


class TestDockerTransport:
    """What only the new transport has to get right."""

    def test_service_uses_the_setting(self, docker_oracle, settings):
        code = "def f(x):\n    return (x, {x})"
        for transport in ("process", "docker"):
            settings.ORACLE_TRANSPORT = transport
            with patch.object(
                docker_oracle, "run_python_child", wraps=docker_oracle.run_python_child
            ) as run:
                assert OracleService.call(code, "f", {"x": 1}) == ok((1, {1}))
            assert run.called is (transport == "docker")

    @pytest.mark.parametrize("limits", [{"cpu_s": 1}, {"timeout_s": 1}])
    def test_a_timeout_does_not_cost_the_container(self, docker_oracle, limits):
        with patch.object(
            docker_oracle, "_add_to_pool", wraps=docker_oracle._add_to_pool
        ) as returned:
            outcome = oracle_service.run_oracle_in_container(
                TestLimits.LOOP, "f", {}, **{**LIMITS, **limits}
            )
        assert outcome["error_type"] == "Timeout"
        returned.assert_called_once()

    def test_code_over_the_argument_limit_is_input_too_large(self, docker_oracle):
        code = f"# {'a' * MAX_ARG_BYTES}\ndef f():\n    return 1"
        outcome = oracle_service.run_oracle_in_container(code, "f", {}, **LIMITS)
        assert outcome["error_type"] == "InputTooLarge"
        assert "aaa" not in outcome["error"]

    def test_child_environment_is_empty(self, docker_oracle):
        ended = docker_oracle.run_python_child(
            "import os, sys; print(dict(os.environ), sys.argv[1:], sys.stdin.read())",
            ["a b", "$(id)"],
            "'; id #",
            timeout=10,
        )
        # The interpreter sets LC_CTYPE itself in the C locale (PEP 538).
        assert ended.stdout.replace("'LC_CTYPE': 'C.UTF-8'", "") == (
            "{} ['a b', '$(id)'] '; id #\n"
        )

    def test_one_off_containers_work_too(self, docker_oracle):
        """Without the pool (the E2E jobs) the launcher is PID 1."""
        with patch.object(docker_oracle, "pool_enabled", False):
            assert in_container("def f(x):\n    return (x,)", {"x": 1}) == ok((1,))
            assert in_container(TestLimits.LOOP, {}, cpu_s=1) == failed(
                "Timeout", "Oracle exceeded its CPU time limit."
            )

    def test_latency_is_bounded(self, docker_oracle):
        """Not a benchmark: only catches a transport that became unusable."""
        started = time.monotonic()
        oracle_service.run_oracle_in_container(
            "def f():\n    return 1", "f", {}, **LIMITS
        )
        assert time.monotonic() - started < 3


@pytest.mark.django_db
@pytest.mark.usefixtures("same_python")
def test_parity_command_on_stored_problems():
    """oracle_parity_check with nothing replaced."""
    probeable = ProbeableCodeProblemFactory(
        reference_solution="def mystery(x):\n    return (x, {x, x + 1}, 1 / x)"
    )
    for x in (3, 0):
        TestCaseFactory(problem=probeable, inputs=[x])
    RefuteProblemFactory()
    out = io.StringIO()
    call_command("oracle_parity_check", stdout=out)
    assert "2 problems, 3 calls, 0 skipped, 0 differences" in out.getvalue()


def in_container(code, args, **limits):
    return oracle_service.run_oracle_in_container(
        code, "f", args, **{**LIMITS, **limits}
    )
