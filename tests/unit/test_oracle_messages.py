"""Golden texts: what students read when an oracle call fails.

Every message ProbeService and Refute can produce from a real run, exactly,
with the signature shown and hidden. ``tests/sandbox/test_oracle_docker.py``
runs the same tests with the oracle in a sandbox container: a change of
transport must not change a word.
"""

import pytest

from purplex.problems_app.handlers.refute.handler import _safe_execute
from purplex.problems_app.services import oracle_sandbox
from purplex.problems_app.services.probe_service import ProbeService

pytestmark = pytest.mark.unit

HIDDEN = "These inputs could not be evaluated. Try different values."
LOOP = "def f(x):\n    while True:\n        pass"

# name: (code, args, probe with the signature shown, probe with it hidden,
#        refute)
FAILURES = {
    "function-not-found": (
        "def g(x):\n    return x",
        {"x": 1},
        "Function 'f' not defined in reference solution",
        "Function 'f' not defined in reference solution",
        "Function 'f' not defined in code",
    ),
    "timeout": (
        LOOP,
        {"x": 1},
        "The oracle took too long on these inputs. Try smaller values.",
        "The oracle took too long on these inputs. Try smaller values.",
        "The function took too long on these inputs. Try smaller values.",
    ),
    "memory": (
        "def f(x):\n    return [0] * (10 ** x)",
        {"x": 9},
        "The oracle ran out of memory on these inputs. Try smaller values.",
        "The oracle ran out of memory on these inputs. Try smaller values.",
        "The function ran out of memory on these inputs. Try smaller values.",
    ),
    "input-too-large": (
        "def f(x):\n    return 1",
        {"x": "a" * 10_000},
        "Probe inputs are too large.",
        "Probe inputs are too large.",
        "These inputs are too large.",
    ),
    "type-error": (
        "def f(x):\n    return x + 1",
        {"x": "a"},
        'Invalid arguments: can only concatenate str (not "int") to str',
        HIDDEN,
        'can only concatenate str (not "int") to str',
    ),
    "missing-argument": (
        "def f(x, y):\n    return x",
        {"x": 1},
        "Invalid arguments: f() missing 1 required positional argument: 'y'",
        HIDDEN,
        "f() missing 1 required positional argument: 'y'",
    ),
    "extra-argument": (
        "def f(x):\n    return x",
        {"x": 1, "z": 2},
        "Invalid arguments: f() got an unexpected keyword argument 'z'",
        HIDDEN,
        "f() got an unexpected keyword argument 'z'",
    ),
    "value-error": (
        "def f(x):\n    return int(x)",
        {"x": "abc"},
        "invalid literal for int() with base 10: 'abc'",
        HIDDEN,
        "invalid literal for int() with base 10: 'abc'",
    ),
    "index-error": (
        "def f(x):\n    return x[3]",
        {"x": [1]},
        "list index out of range",
        HIDDEN,
        "list index out of range",
    ),
    "name-error": (
        "def f(x):\n    return open(x)",
        {"x": "a"},
        "name 'open' is not defined",
        HIDDEN,
        "name 'open' is not defined",
    ),
    "import": (
        "import os\ndef f(x):\n    return x",
        {"x": 1},
        "__import__ not found",
        HIDDEN,
        "__import__ not found",
    ),
    # NaN and infinity end the same way, but json words them differently per
    # Python version; test_oracle_python_parity.py has their exact text.
    "not-serializable": (
        "def f(x):\n    return len",
        {"x": 1},
        "Result could not be serialized: "
        "Result of type builtin_function_or_method is not JSON serializable",
        HIDDEN,
        "Result could not be serialized: "
        "Result of type builtin_function_or_method is not JSON serializable",
    ),
    "result-too-large": (
        "def f(x):\n    return 'a' * x",
        {"x": 2_000_000},
        "Result is too large.",
        HIDDEN,
        "Result is too large.",
    ),
}


@pytest.fixture
def without_free_slots(settings):
    settings.PROBE_SANDBOX = {**settings.PROBE_SANDBOX, "QUEUE_TIMEOUT_SECONDS": 0.05}
    slots = oracle_sandbox._get_slots(settings.PROBE_SANDBOX["MAX_CONCURRENT"])
    held = 0
    while slots.acquire(blocking=False):
        held += 1
    yield
    for _ in range(held):
        slots.release()


class TestFailureMessages:
    @pytest.mark.parametrize("case", FAILURES)
    def test_probe(self, case):
        code, args, shown, hidden, _ = FAILURES[case]
        for reveal_types, message in ((True, shown), (False, hidden)):
            assert ProbeService._execute_oracle(
                code, "f", args, reveal_types=reveal_types
            ) == {"success": False, "result": None, "error": message}

    @pytest.mark.parametrize("case", FAILURES)
    def test_refute(self, case):
        code, args, _, _, message = FAILURES[case]
        result = _safe_execute(code, "f", args)
        assert result["error"] == message
        assert result["success"] is False
        assert result["result"] is None

    @pytest.mark.usefixtures("without_free_slots")
    def test_busy(self):
        code = "def f(x):\n    return x"
        for reveal_types in (True, False):
            assert (
                ProbeService._execute_oracle(
                    code, "f", {"x": 1}, reveal_types=reveal_types
                )["error"]
                == "The oracle is busy right now. Try again in a moment."
            )
        assert (
            _safe_execute(code, "f", {"x": 1})["error"]
            == "The checker is busy right now. Try again in a moment."
        )

    def test_success_is_the_same_shown_or_hidden(self):
        for reveal_types in (True, False):
            assert ProbeService._execute_oracle(
                "def f(x):\n    return (x, {x})",
                "f",
                {"x": 1},
                reveal_types=reveal_types,
            ) == {"success": True, "result": (1, {1}), "error": None}
