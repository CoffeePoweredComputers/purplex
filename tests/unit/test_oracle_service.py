"""OracleService: routing, outcomes, and the cache of compiled files.

The Docker service and Redis are stand-ins here. Real containers:
tests/sandbox/test_oracle_*.py.
"""

import json
from unittest.mock import MagicMock, patch

import pytest
import redis

from purplex.problems_app.services import oracle_sandbox, oracle_service
from purplex.problems_app.services.docker_execution_service import (
    MAX_ARCHIVE_CHARS,
    ArgumentTooLargeError,
    CallResult,
    ChildExit,
)
from purplex.problems_app.services.oracle_service import (
    CACHE_TTL_SECONDS,
    COMPILE_ERROR,
    DEMO_MAX_CONCURRENT,
    OracleService,
)

pytestmark = pytest.mark.unit

SIGNATURE = "def f(x: int) -> int"
C_CODE = "int f(int x) { return x + 1; }"
JAVA_CODE = "public static int f(int x) { return x + 1; }"
ARCHIVE = "QUJDRA=="
OTHER_ARCHIVE = "RUZHSA=="

SANDBOX_DOWN = {
    "ok": False,
    "error_type": "SandboxError",
    "error": "Oracle sandbox failed.",
}


class FakeRedis:
    def __init__(self):
        self.data = {}
        self.ttl = {}

    def getrange(self, key, start, end):
        return self.data.get(key, "")[start : end + 1]

    def set(self, key, value, ex=None):
        self.data[key] = value
        self.ttl[key] = ex

    def delete(self, key):
        self.data.pop(key, None)


@pytest.fixture
def cache():
    client = FakeRedis()
    with patch.object(oracle_service, "get_rate_limit_client", return_value=client):
        yield client


@pytest.fixture(autouse=True)
def no_remembered_compile_errors():
    oracle_service._compile_errors.clear()
    yield
    oracle_service._compile_errors.clear()


@pytest.fixture
def docker_service(cache):
    """Compiles to ARCHIVE; returns 2 for every call."""

    def run_call(job, input_text, *, run_timeout, archive=None):
        return CallResult(
            record={"value": 2}, archive=ARCHIVE if archive is None else None
        )

    service = MagicMock()
    service.docker_image = "purplex/sandbox:2"
    service.image_id = "sha256:1"
    service.max_cpu_percent = 100
    service.run_call.side_effect = run_call
    with patch.object(
        oracle_service, "get_shared_docker_service", return_value=service
    ):
        yield service


def call(code=C_CODE, args=None, name="f", language="c", signature=SIGNATURE, **kwargs):
    return OracleService.call(
        code,
        name,
        {"x": 1} if args is None else args,
        language=language,
        signature=signature,
        **kwargs,
    )


def archives_used(service):
    return [c.kwargs["archive"] for c in service.run_call.call_args_list]


class TestPythonRouting:
    @pytest.mark.parametrize("demo", [False, True])
    @pytest.mark.parametrize(
        ("transport", "target"),
        [
            ("process", (oracle_sandbox, "run_oracle_sandboxed")),
            ("docker", (oracle_service, "run_oracle_in_container")),
        ],
    )
    def test_transport_and_limits(self, settings, transport, target, demo):
        settings.ORACLE_TRANSPORT = transport
        settings.PROBE_SANDBOX = {
            "TIMEOUT_SECONDS": 11,
            "CPU_SECONDS": 12,
            "MEMORY_MB": 13,
            "MAX_INPUT_BYTES": 14,
            "MAX_CONCURRENT": 15,
            "QUEUE_TIMEOUT_SECONDS": 16,
        }
        outcome = {"ok": True, "result": (1, 2)}
        with patch.object(*target, return_value=outcome) as run:
            assert OracleService.call("code", "f", {"x": 1}, demo=demo) is outcome
        run.assert_called_once_with(
            "code",
            "f",
            {"x": 1},
            timeout_s=11,
            cpu_s=12,
            memory_mb=13,
            max_input_bytes=14,
            max_concurrent=DEMO_MAX_CONCURRENT if demo else 15,
            queue_timeout_s=16,
            pool="demo" if demo else "default",
        )

    def test_unknown_transport(self, settings):
        settings.ORACLE_TRANSPORT = "dokcer"
        with pytest.raises(ValueError, match="dokcer"):
            OracleService.call("def f():\n    return 1", "f", {})

    def test_unknown_language(self):
        with pytest.raises(ValueError):
            call(language="cobol")


class TestPythonInDocker:
    @pytest.fixture(autouse=True)
    def on_docker(self, settings):
        settings.ORACLE_TRANSPORT = "docker"

    def test_request_and_result(self, docker_service):
        docker_service.run_python_child.return_value = ChildExit(
            0,
            '{"ok": true, "result": {"__oracle_type__": "tuple", "items": [1]}}\n',
            "",
        )
        outcome = OracleService.call("code", "f", {"x": "h\u00e9"})
        assert outcome == {"ok": True, "result": (1,)}
        script, child_args, request = docker_service.run_python_child.call_args.args
        assert "def main()" in script
        assert child_args == ["2", str(256 * 2**20)]
        assert json.loads(request) == {
            "code": "code",
            "function_name": "f",
            "args": {"x": "h\u00e9"},
        }

    @pytest.mark.parametrize(
        ("percent", "factor"), [(100, 1), (200, 1), (50, 2), (25, 4)]
    )
    def test_wall_limit_leaves_the_cpu_time_the_oracle_may_use(
        self, docker_service, settings, percent, factor
    ):
        """At half a CPU, 3 s of wall clock is less than CPU_SECONDS."""
        docker_service.max_cpu_percent = percent
        docker_service.run_python_child.return_value = ChildExit(-9, "", "", True)
        OracleService.call("code", "f", {})
        limits = settings.PROBE_SANDBOX
        timeout = docker_service.run_python_child.call_args.kwargs["timeout"]
        assert timeout == limits["TIMEOUT_SECONDS"] * factor
        assert timeout * min(percent, 100) / 100 > limits["CPU_SECONDS"]

    def test_docker_unavailable(self):
        with (
            patch.object(
                oracle_service, "get_shared_docker_service", side_effect=OSError("no")
            ),
            patch.object(oracle_service, "logger") as logger,
        ):
            assert OracleService.call("code", "f", {}) == SANDBOX_DOWN
            assert call() == SANDBOX_DOWN
        assert logger.exception.call_count == 2

    @pytest.mark.parametrize(
        ("ended", "error_type"),
        [
            (None, "SandboxError"),
            (ChildExit(-9, "", "", timed_out=True), "Timeout"),
            (ChildExit(-24, "", ""), "Timeout"),  # SIGXCPU
            (ChildExit(-9, "", ""), "SandboxError"),
            (ChildExit(0, "", ""), "SandboxError"),
            (ChildExit(0, "not json", ""), "SandboxError"),
        ],
    )
    def test_how_the_child_ended(self, docker_service, ended, error_type):
        docker_service.run_python_child.return_value = ended
        assert OracleService.call("code", "f", {})["error_type"] == error_type

    def test_too_large_for_an_argument(self, docker_service):
        docker_service.run_python_child.side_effect = ArgumentTooLargeError("big")
        assert OracleService.call("code", "f", {})["error_type"] == "InputTooLarge"

    def test_large_input_never_reaches_docker(self, docker_service):
        outcome = OracleService.call("code", "f", {"x": "a" * 10_000})
        assert outcome["error_type"] == "InputTooLarge"
        docker_service.run_python_child.assert_not_called()


class TestCompiledOutcomes:
    @pytest.mark.parametrize(("language", "code"), [("c", C_CODE), ("java", JAVA_CODE)])
    def test_success(self, docker_service, settings, language, code):
        outcome = call(code, {"x": 41}, language=language)
        assert outcome == {"ok": True, "result": 2}
        job, text = docker_service.run_call.call_args.args
        assert text == "41\n"
        assert "41" not in job.student_source
        assert (
            docker_service.run_call.call_args.kwargs["run_timeout"]
            == settings.PROBE_SANDBOX["TIMEOUT_SECONDS"]
        )

    @pytest.mark.parametrize(
        ("record", "error_type", "error"),
        [
            (
                {"error": "java.lang.X: a", "error_type": "X"},
                "X",
                "java.lang.X: a",
            ),
            ({"error": "slow", "error_type": "Timeout"}, "Timeout", "slow"),
            ({"error": "crashed", "error_type": "SIGSEGV"}, "SIGSEGV", "crashed"),
            ({"error": "m", "error_type": "OutOfMemoryError"}, "MemoryError", "m"),
            ({"error": "no length"}, "SerializationError", "no length"),
            (
                {"error": "internal detail", "error_type": "SandboxError"},
                "SandboxError",
                "Oracle sandbox failed.",
            ),
        ],
    )
    def test_errors(self, docker_service, record, error_type, error):
        docker_service.run_call.side_effect = None
        docker_service.run_call.return_value = CallResult(record=record)
        assert call() == {"ok": False, "error_type": error_type, "error": error}

    @pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "[1.0, NaN]"])
    def test_non_finite_results(self, docker_service, value):
        docker_service.run_call.side_effect = None
        docker_service.run_call.return_value = CallResult(
            record={"value": json.loads(value)}
        )
        assert call()["error_type"] == "SerializationError"
        assert "not a finite number" in call()["error"]

    def test_compile_error_text_is_only_logged(self, docker_service, cache):
        compiler_text = "Solution.java:1: int answer = 42;"
        docker_service.run_call.side_effect = None
        docker_service.run_call.return_value = CallResult(compile_error=compiler_text)
        with patch.object(oracle_service, "logger") as logger:
            outcome = call()
        assert outcome == {
            "ok": False,
            "error_type": "CompileError",
            "error": COMPILE_ERROR,
        }
        assert compiler_text in logger.error.call_args.args
        assert cache.data == {}

    @pytest.mark.parametrize(
        "changes",
        [
            {"signature": None},
            {"signature": "def f(x: dict) -> int"},
            {"signature": "nonsense"},
            {"name": "f(); int g"},
            {"code": "int f(int x) { return 1; }\0"},
        ],
    )
    def test_authoring_mistakes(self, docker_service, changes):
        outcome = call(**changes)
        assert outcome["error_type"] == "CompileError"
        assert outcome["error"] == COMPILE_ERROR
        docker_service.run_call.assert_not_called()

    @pytest.mark.parametrize(
        ("args", "error"),
        [
            ({}, "Missing parameter(s): x"),
            ({"x": 1, "y": 1}, "Unknown parameter(s): y"),
            ({"x": "1"}, "Parameter 'x': expected an int, got str '1'"),
        ],
    )
    def test_invalid_input(self, docker_service, args, error):
        outcome = call(args=args)
        assert outcome == {"ok": False, "error_type": "InvalidInput", "error": error}
        docker_service.run_call.assert_not_called()

    def test_input_too_large(self, docker_service):
        outcome = call(args={"x": "a" * 10_000})
        assert outcome["error_type"] == "InputTooLarge"
        docker_service.run_call.assert_not_called()

    @pytest.mark.parametrize("demo", [False, True])
    def test_busy_pool(self, docker_service, settings, demo):
        settings.PROBE_SANDBOX = {
            **settings.PROBE_SANDBOX,
            "QUEUE_TIMEOUT_SECONDS": 0.01,
        }
        slots = oracle_sandbox._get_slots(1, "demo" if demo else "default")
        held = 0
        while slots.acquire(blocking=False):
            held += 1
        try:
            assert call(demo=demo)["error_type"] == "Busy"
            assert call(demo=not demo)["ok"] is True
        finally:
            for _ in range(held):
                slots.release()


class TestCache:
    def key(self, cache):
        (key,) = cache.data
        return key

    def test_second_call_uses_the_compiled_files(self, docker_service, cache):
        assert call(args={"x": 1}) == call(args={"x": 2})
        assert archives_used(docker_service) == [None, ARCHIVE]
        assert cache.ttl[self.key(cache)] == CACHE_TTL_SECONDS == 7 * 24 * 3600

    @pytest.mark.parametrize(
        "changes",
        [
            {"code": C_CODE + " "},
            {"name": "g"},
            {"signature": "def f(x: int) -> bool"},
            {"language": "java", "code": JAVA_CODE},
        ],
    )
    def test_key_covers_what_was_compiled(self, docker_service, cache, changes):
        call()
        call(**changes)
        assert archives_used(docker_service) == [None, None]
        assert len(cache.data) == 2

    def test_key_covers_an_image_rebuilt_under_its_tag(self, docker_service, cache):
        call()
        docker_service.image_id = "sha256:2"
        call()
        assert archives_used(docker_service) == [None, None]

    def test_key_covers_how_the_source_is_wrapped(self, docker_service, cache):
        """Java compiles the solution inside a class with default imports."""
        call(JAVA_CODE, language="java")
        with patch(
            "purplex.problems_app.languages.java._solution_source",
            side_effect=lambda code: "import java.math.*;\n" + code,
        ):
            call(JAVA_CODE, language="java")
        assert archives_used(docker_service) == [None, None]

    def test_key_covers_the_image_and_the_harness(self, docker_service, cache):
        call()
        docker_service.docker_image = "purplex/sandbox:3"
        call()
        with patch("purplex.problems_app.languages.c._CALL_SUPPORT", "/* new */"):
            call()
        assert archives_used(docker_service) == [None] * 3

    @pytest.mark.parametrize(
        "tamper",
        [
            lambda value: value.replace(ARCHIVE, OTHER_ARCHIVE),
            lambda value: "0" * 64 + ":" + ARCHIVE,
            lambda value: ARCHIVE,
            lambda value: value + "\n",
            lambda value: value[:-1],
            lambda value: "garbage",
            lambda value: value + "A" * MAX_ARCHIVE_CHARS,
        ],
        ids=[
            "other-archive",
            "forged-hmac",
            "no-hmac",
            "newline",
            "truncated",
            "garbage",
            "oversized",
        ],
    )
    def test_tampered_entry_is_dropped_and_recompiled(
        self, docker_service, cache, tamper
    ):
        call()
        key = self.key(cache)
        good = cache.data[key]
        cache.data[key] = tamper(good)
        with patch.object(cache, "delete", wraps=cache.delete) as delete:
            assert call() == {"ok": True, "result": 2}
        delete.assert_called_once_with(key)
        assert archives_used(docker_service) == [None, None]
        assert cache.data[key] == good

    def test_entry_of_another_problem_is_refused(self, docker_service, cache):
        """The HMAC covers the key, so a stored program cannot be moved."""
        call()
        first = self.key(cache)
        call(C_CODE + " ")
        (second,) = set(cache.data) - {first}
        cache.data[second] = cache.data[first]
        call(C_CODE + " ")
        assert archives_used(docker_service)[-1] is None

    def test_hmac_depends_on_the_secret_key(self, docker_service, cache, settings):
        call()
        settings.SECRET_KEY = "another secret"  # pragma: allowlist secret
        call()
        assert archives_used(docker_service) == [None, None]

    def test_archive_the_sandbox_refuses_is_replaced(self, docker_service, cache):
        call()
        compile_and_run = docker_service.run_call.side_effect

        def refuse(job, text, *, run_timeout, archive=None):
            if archive is not None:
                return CallResult(archive_rejected=True)
            return compile_and_run(job, text, run_timeout=run_timeout)

        docker_service.run_call.side_effect = refuse
        with patch.object(cache, "delete", wraps=cache.delete) as delete:
            assert call() == {"ok": True, "result": 2}
        delete.assert_called_once()
        assert archives_used(docker_service) == [None, ARCHIVE, None]
        assert len(cache.data) == 1

    def test_failing_run_still_keeps_the_compiled_files(self, docker_service, cache):
        docker_service.run_call.side_effect = None
        docker_service.run_call.return_value = CallResult(
            record={"error": "e", "error_type": "SIGSEGV"}, archive=ARCHIVE
        )
        call()
        assert len(cache.data) == 1

    def test_redis_down_means_compiling(self, docker_service):
        client = MagicMock()
        for method in ("getrange", "set", "delete"):
            getattr(client, method).side_effect = redis.ConnectionError("down")
        with patch.object(oracle_service, "get_rate_limit_client", return_value=client):
            assert call() == {"ok": True, "result": 2}
            assert call() == {"ok": True, "result": 2}
        assert archives_used(docker_service) == [None, None]


class TestCompileErrors:
    BROKEN = CallResult(compile_error="solution.c:1:1: error: expected ';'")

    @pytest.fixture(autouse=True)
    def broken(self, docker_service):
        docker_service.run_call.side_effect = None
        docker_service.run_call.return_value = self.BROKEN

    def test_not_compiled_again_for_a_while(self, docker_service):
        """Every probe of a broken problem would hold a slot for a compile."""
        assert call()["error_type"] == call()["error_type"] == "CompileError"
        assert docker_service.run_call.call_count == 1
        call(C_CODE + " ")  # an edited solution is tried at once
        assert docker_service.run_call.call_count == 2

    def test_compiled_again_later(self, docker_service):
        with patch.object(oracle_service, "time") as time:
            time.monotonic.return_value = 1000.0
            call()
            time.monotonic.return_value += oracle_service.COMPILE_ERROR_TTL_SECONDS
            call()
        assert docker_service.run_call.call_count == 2
        assert len(oracle_service._compile_errors) == 1

    def check(self, code=C_CODE, signature=SIGNATURE):
        return OracleService.compile_error(code, "f", language="c", signature=signature)

    def test_the_author_gets_the_message(self):
        assert self.check() == "solution.c:1:1: error: expected ';'"

    def test_a_job_that_cannot_be_built(self, docker_service):
        assert "NUL" in self.check(C_CODE + "\0")
        docker_service.run_call.assert_not_called()

    def test_compiles(self, docker_service, cache):
        docker_service.run_call.return_value = CallResult(
            record={"error": "x", "error_type": "SandboxError"}, archive=ARCHIVE
        )
        assert self.check() is None
        assert len(cache.data) == 1  # the first student's call is warm

    def test_unknown_when_there_is_no_sandbox(self):
        with patch.object(
            oracle_service, "get_shared_docker_service", side_effect=OSError("no")
        ):
            assert self.check() is None
