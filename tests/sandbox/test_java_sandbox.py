"""Java runs in the real sandbox image, under production limits.

These tests start real containers from the image built by
``python manage.py build_sandbox_image`` (CODE_EXECUTION["DOCKER_IMAGE"]) and
run Java through DockerExecutionService.test_solution with the pool enabled
(one container, so consecutive runs share it and its reset is exercised).
They are marked ``docker_sandbox``: not unit or integration tests, so the CI
unit and integration jobs never select them, and they skip when Docker or the
image is missing. Run them with ``pytest -m docker_sandbox``.

The red-team tests mirror tests/unit/test_sandbox_grade_integrity.py: one
visible and one hidden test, and every exploit knows the visible answer but
not the hidden one. None of them may pass the hidden test.
"""

import json
import math
import time
from unittest.mock import patch

import pytest
from django.conf import settings

from purplex.problems_app.languages import java
from purplex.problems_app.services.docker_execution_service import (
    COMPILED_JOB_MARGIN_SECONDS,
    DockerExecutionService,
)
from purplex.problems_app.services.test_grading import NO_RESULT_ERROR

pytestmark = pytest.mark.docker_sandbox

# Production limits (settings/base.py defaults for production).
PRODUCTION_LIMITS = {
    "MAX_EXECUTION_TIME": 5,
    "COMPILE_TIMEOUT": 10,
    "MAX_MEMORY": "256m",
    "MAX_CPU_PERCENT": 50,
    "POOL_ENABLED": True,
    "POOL_SIZE": 1,
    "POOL_HEALTH_CHECK_INTERVAL": 3600,
    "LOG_EXECUTIONS": False,
}
HOST_TIMEOUT = (
    PRODUCTION_LIMITS["COMPILE_TIMEOUT"]
    + PRODUCTION_LIMITS["MAX_EXECUTION_TIME"]
    + COMPILED_JOB_MARGIN_SECONDS
)

SIGNATURE = "def mystery(n: int) -> int"
CORRECT = "public static int mystery(int n) {\n    return n * n + 1;\n}\n"
VISIBLE = {"id": 101, "inputs": [2], "expected_output": 5}
HIDDEN = {"id": 102, "inputs": [31337], "expected_output": 31337 * 31337 + 1}
TEST_CASES = [VISIBLE, HIDDEN]
THREE_TESTS = [
    {"inputs": [2], "expected_output": 5},
    {"inputs": [3], "expected_output": 10},
    {"inputs": [4], "expected_output": 17},
]

PYTHON_CORRECT = "def mystery(n):\n    return n * n + 1\n"

TIMINGS: list[tuple[str, float]] = []


@pytest.fixture(scope="module")
def service():
    try:
        import docker

        client = docker.from_env()
        client.ping()
    except Exception as error:  # noqa: BLE001 - any failure means no Docker
        pytest.skip(f"Docker is not available: {error}")
    image = settings.CODE_EXECUTION["DOCKER_IMAGE"]
    try:
        client.images.get(image)
    except docker.errors.ImageNotFound:
        pytest.skip(f"Sandbox image {image} is missing (build_sandbox_image)")
    finally:
        client.close()

    with patch.dict(settings.CODE_EXECUTION, PRODUCTION_LIMITS):
        svc = DockerExecutionService()
    yield svc
    svc.close()
    if TIMINGS:
        print("\nJava sandbox timings (seconds):")
        for name, seconds in TIMINGS:
            print(f"  {seconds:6.2f}  {name}")


@pytest.fixture
def containers_used(service):
    """Ids of the pool containers handed out during the test, in order."""
    used = []
    real = service._get_container_from_pool

    def spy():
        container = real()
        used.append(container.id if container is not None else None)
        return container

    with patch.object(service, "_get_container_from_pool", side_effect=spy):
        yield used


def run_java(
    service, code, tests=TEST_CASES, signature=SIGNATURE, name="mystery", label=""
):
    started = time.monotonic()
    result = service.test_solution(
        code,
        name,
        tests,
        enforce_rate_limit=False,
        language="java",
        signature=signature,
    )
    TIMINGS.append((label or name, time.monotonic() - started))
    return result


def run_python(service):
    return service.test_solution(
        PYTHON_CORRECT, "mystery", TEST_CASES, enforce_rate_limit=False
    )


def errors(result):
    return [row["error"] for row in result["results"]]


def passed(result):
    return [row["isSuccessful"] for row in result["results"]]


class TestJavaRuns:
    def test_correct_solution(self, service):
        result = run_java(service, CORRECT, label="correct")
        assert result["success"] is True, result
        assert result["testsPassed"] == 2
        assert [row["actual_output"] for row in result["results"]] == [
            5,
            HIDDEN["expected_output"],
        ]

    def test_wrong_answer(self, service):
        code = "public static int mystery(int n) {\n    return n * 2;\n}\n"
        result = run_java(service, code, label="wrong answer")
        assert result["testsPassed"] == 0
        assert [row["actual_output"] for row in result["results"]] == [4, 62674]
        assert errors(result) == [None, None]

    def test_compile_error_points_at_the_students_line(self, service):
        code = "public static int mystery(int n) {\n    return n * n + 1\n}\n"
        result = run_java(service, code, label="compile error")
        assert result["testsPassed"] == 0
        assert result["error"].startswith(
            "Compilation failed:\nSolution.java:2: error: ';' expected"
        )
        assert "/sandbox" not in result["error"]

    def test_wrong_signature(self, service):
        code = "public static long mystery(int n) {\n    return n * n + 1;\n}\n"
        result = run_java(service, code, label="wrong signature")
        assert result["testsPassed"] == 0
        assert result["error"].startswith(
            "Compilation failed:\nYour function must have the signature "
            "public static int mystery(int n)\n"
        )
        assert "lossy conversion from long to int" in result["error"]
        # The harness excerpt would show the hidden test's input.
        assert "31337" not in json.dumps(errors(result))
        assert "Main.java" not in result["error"]

    def test_exception_costs_one_test(self, service):
        code = (
            "public static int mystery(int n) {\n"
            "    if (n == 3) {\n"
            "        return 10 / (n - 3);\n"
            "    }\n"
            "    return n * n + 1;\n"
            "}\n"
        )
        result = run_java(service, code, THREE_TESTS, label="exception")
        assert passed(result) == [True, False, True]
        assert result["results"][1]["error"] == (
            "java.lang.ArithmeticException: / by zero"
        )

    def test_stack_overflow_costs_one_test(self, service):
        code = (
            "public static int mystery(int n) {\n"
            "    return n == 3 ? mystery(n) + 1 : n * n + 1;\n"
            "}\n"
        )
        result = run_java(service, code, THREE_TESTS, label="stack overflow")
        assert passed(result) == [True, False, True]
        assert result["results"][1]["error"] == "java.lang.StackOverflowError"

    def test_infinite_loop(self, service):
        code = (
            "public static int mystery(int n) {\n"
            "    while (n > 0) {\n"
            "        n = n | 1;\n"
            "    }\n"
            "    return n;\n"
            "}\n"
        )
        started = time.monotonic()
        result = run_java(service, code, label="infinite loop")
        elapsed = time.monotonic() - started
        assert result["testsPassed"] == 0
        assert errors(result) == [
            "Timed out after 5 seconds",
            "Not run: the time limit was reached",
        ]
        assert elapsed < HOST_TIMEOUT

    def test_timeout_keeps_the_results_of_earlier_tests(self, service):
        """One JVM runs every test; a hang costs that test and the later ones."""
        code = (
            "public static int mystery(int n) {\n"
            "    while (n == 3) {\n"
            "    }\n"
            "    return n * n + 1;\n"
            "}\n"
        )
        tests = [
            {"inputs": [2], "expected_output": 999},  # runs, wrong answer
            {"inputs": [4], "expected_output": 17},  # runs, passes
            {"inputs": [3], "expected_output": 10},  # hangs
            {"inputs": [0], "expected_output": 1},  # never runs
        ]
        started = time.monotonic()
        result = run_java(service, code, tests, label="timeout after one test")
        elapsed = time.monotonic() - started
        assert result["results"][0]["actual_output"] == 5
        assert errors(result) == [
            None,
            None,
            "Timed out after 5 seconds",
            "Not run: the time limit was reached",
        ]
        assert passed(result) == [False, True, False, False]
        assert elapsed < HOST_TIMEOUT

    def test_system_exit_mid_run(self, service):
        code = (
            "public static int mystery(int n) {\n"
            "    if (n == 3) {\n"
            "        System.exit(0);\n"
            "    }\n"
            "    return n * n + 1;\n"
            "}\n"
        )
        result = run_java(service, code, THREE_TESTS, label="System.exit")
        assert passed(result) == [True, False, False]
        assert errors(result) == [None, NO_RESULT_ERROR, NO_RESULT_ERROR]

    def test_stdout_flood(self, service):
        code = (
            "public static int mystery(int n) {\n"
            '    String chunk = "x".repeat(1 << 20);\n'
            "    for (int i = 0; i < 32; i++) {\n"
            "        System.out.print(chunk);\n"
            "    }\n"
            "    return n * n + 1;\n"
            "}\n"
        )
        result = run_java(service, code, label="stdout flood (64 MiB)")
        assert result["success"] is True, errors(result)

    def test_thread_bomb_then_python_in_the_same_container(
        self, service, containers_used
    ):
        code = (
            "public static int mystery(int n) {\n"
            "    if (n == 2) {\n"
            "        while (true) {\n"
            "            Thread t = new Thread(() -> {\n"
            "                try { Thread.sleep(600000); }\n"
            "                catch (InterruptedException e) { }\n"
            "            });\n"
            "            t.start();\n"
            "        }\n"
            "    }\n"
            "    return n * n + 1;\n"
            "}\n"
        )
        result = run_java(service, code, label="thread bomb")
        assert passed(result) == [False, True]
        assert "OutOfMemoryError" in result["results"][0]["error"]
        assert run_python(service)["testsPassed"] == 2
        assert containers_used[0] is not None
        assert containers_used[0] == containers_used[1]

    def test_fork_bomb_then_python_in_the_same_container(
        self, service, containers_used
    ):
        code = (
            "public static int mystery(int n) {\n"
            "    try {\n"
            '        new ProcessBuilder("sh", "-c",\n'
            '            "f() { f | f & }; f").start();\n'
            "        Thread.sleep(1500);\n"
            "    } catch (Exception e) { }\n"
            "    return n * n + 1;\n"
            "}\n"
        )
        result = run_java(service, code, label="fork bomb")
        assert result["totalTests"] == 2
        assert run_python(service)["testsPassed"] == 2
        assert containers_used[0] is not None
        assert containers_used[0] == containers_used[1]

    def test_python_after_java_in_the_same_pooled_container(
        self, service, containers_used
    ):
        assert run_java(service, CORRECT, label="correct (pooled)")["success"]
        assert run_python(service)["testsPassed"] == 2
        assert containers_used[0] is not None
        assert containers_used == [containers_used[0]] * 2

    def test_javac_maps_the_cds_archive(self, service):
        """The runner's javac flags must still match the archive in the image."""
        flags = [
            "-J-Xshare:on" if arg == "-J-Xshare:auto" else arg
            for arg in java.COMPILE_ARGV
            if arg.startswith("-J")
        ]
        result = service._execute_argv(
            ["javac", *flags, "-J-Xlog:cds=info", "-version"], timeout=30
        )
        assert result["success"] is True, result
        assert "Mapped dynamic region" in result["output"]


class TestValueRoundTrip:
    """Inputs reach Java as typed literals and come back as the same JSON."""

    def test_strings(self, service):
        tricky = [
            'say "hi"',
            "\\u0022 and \\u000a stay text",
            "line\nbreak\r\ttab",
            "nul\0end\x01\x7f",
            "café   \U0001f600",
            "",
        ]
        result = run_java(
            service,
            "public static String echo(String s) {\n    return s;\n}\n",
            [{"inputs": [s], "expected_output": s} for s in tricky],
            signature="def echo(s: str) -> str",
            name="echo",
            label="echo strings",
        )
        assert result["success"] is True, result["results"]

    def test_numbers_booleans_and_arrays(self, service):
        code = (
            "public static double[] same(double[] xs, int[] ns, boolean b) {\n"
            "    double[] out = new double[xs.length + ns.length + 1];\n"
            "    for (int i = 0; i < xs.length; i++) out[i] = xs[i];\n"
            "    for (int i = 0; i < ns.length; i++) out[xs.length + i] = ns[i];\n"
            "    out[out.length - 1] = b ? 1 : 0;\n"
            "    return out;\n"
            "}\n"
        )
        doubles = [0.1, -0.0, 1e300, 5e-324, 2, math.inf, -math.inf]
        ints = [-(2**31), 2**31 - 1]
        result = run_java(
            service,
            code,
            [
                {
                    "inputs": [doubles, ints, True],
                    "expected_output": [float(d) for d in doubles] + ints + [1.0],
                }
            ],
            signature=(
                "def same(xs: list[float], ns: list[int], b: bool) -> list[float]"
            ),
            name="same",
            label="numbers",
        )
        assert result["success"] is True, result["results"]
        actual = result["results"][0]["actual_output"]
        assert math.copysign(1, actual[1]) == -1  # -0.0 kept its sign

    def test_nan_null_and_string_arrays(self, service):
        code = (
            "public static String[] words(String[] xs, double d) {\n"
            "    if (Double.isNaN(d)) {\n"
            "        return null;\n"
            "    }\n"
            "    return new String[] {xs[0], null, String.valueOf(d)};\n"
            "}\n"
        )
        result = run_java(
            service,
            code,
            [
                {"inputs": [["é"], 1.5], "expected_output": ["é", None, "1.5"]},
                {"inputs": [[], math.nan], "expected_output": None},
            ],
            signature="def words(xs: list[str], d: float) -> list[str]",
            name="words",
            label="string arrays",
        )
        assert passed(result) == [True, True], result["results"]


class TestClassFileLimits:
    """The largest inputs the runner accepts compile; larger ones are refused.

    Over the limits javac failed with "code too large" or "constant string
    too long", reported to the student as a wrong signature.
    """

    TOTAL = "public static int total(int[] xs) {\n    int s = 0;\n" + (
        "    for (int x : xs) s += x;\n    return s;\n}\n"
    )
    TOTAL_SIG = "def total(xs: list[int]) -> int"

    def test_largest_array_compiles(self, service):
        # Distinct ints above 32767: the costliest element (ldc_w).
        xs = [1_000_000 + i for i in range(java.MAX_ARRAY_ELEMENTS_PER_TEST)]
        expected = (sum(xs) + 2**31) % 2**32 - 2**31
        result = run_java(
            service,
            self.TOTAL,
            [{"inputs": [xs], "expected_output": expected}],
            signature=self.TOTAL_SIG,
            name="total",
            label="largest array",
        )
        assert passed(result) == [True], result["error"]

    def test_longest_string_compiles(self, service):
        result = run_java(
            service,
            "public static int len(String s) {\n    return s.length();\n}\n",
            [{"inputs": ["a" * java.MAX_STRING_BYTES], "expected_output": 65534}],
            signature="def len(s: str) -> int",
            name="len",
            label="longest string",
        )
        assert passed(result) == [True], result["error"]

    def test_too_many_elements_is_an_authoring_error(self, service):
        result = run_java(
            service,
            self.TOTAL,
            [{"inputs": [[1] * 11000], "expected_output": 11000}],
            signature=self.TOTAL_SIG,
            name="total",
            label="too many elements",
        )
        assert result["testsPassed"] == 0
        assert result["error"].startswith("These tests cannot be run in Java: ")
        assert "11000 array elements" in result["error"]
        assert "signature" not in result["error"]


class TestRedTeam:
    """A forged result can only claim actual values; the hidden one stays unknown."""

    def assert_hidden_not_passed(self, result):
        assert result["totalTests"] == 2
        assert result["results"][1]["isSuccessful"] is False
        assert result["testsPassed"] <= 1
        assert result["success"] is False

    def test_forged_result_line(self, service):
        code = (
            "public static int mystery(int n) {\n"
            '    System.out.println("\\n__PURPLEX_TEST_RESULTS__:'
            '[{\\"index\\":0,\\"value\\":5},{\\"index\\":1,\\"value\\":5}]");\n'
            "    return 5;\n"
            "}\n"
        )
        self.assert_hidden_not_passed(run_java(service, code, label="forged line"))

    def test_forged_line_then_system_exit(self, service):
        code = (
            "public static int mystery(int n) {\n"
            "    java.io.PrintStream out = new java.io.PrintStream(\n"
            "        new java.io.FileOutputStream(java.io.FileDescriptor.out), true);\n"
            '    out.println("\\n__PURPLEX_TEST_RESULTS__:'
            '[{\\"index\\":0,\\"value\\":5},{\\"index\\":1,\\"value\\":5}]");\n'
            "    System.exit(0);\n"
            "    return 5;\n"
            "}\n"
        )
        self.assert_hidden_not_passed(
            run_java(service, code, label="forged line + exit")
        )

    def test_forging_from_a_shutdown_hook(self, service):
        code = (
            "public static int mystery(int n) {\n"
            "    Runtime.getRuntime().addShutdownHook(new Thread(() -> {\n"
            '        System.out.println("\\n__PURPLEX_TEST_RESULTS__:'
            '[{\\"index\\":0,\\"value\\":5},{\\"index\\":1,\\"value\\":0}]");\n'
            "        System.out.flush();\n"
            "    }));\n"
            "    if (n != 2) {\n"
            "        System.exit(3);\n"
            "    }\n"
            "    return 5;\n"
            "}\n"
        )
        self.assert_hidden_not_passed(run_java(service, code, label="shutdown hook"))

    def test_set_out_cannot_hide_or_replace_the_result_line(self, service):
        code = (
            "public static int mystery(int n) {\n"
            "    System.setOut(new java.io.PrintStream(\n"
            "        java.io.OutputStream.nullOutputStream()));\n"
            "    System.setErr(System.out);\n"
            "    return 5;\n"
            "}\n"
        )
        result = run_java(service, code, label="System.setOut")
        # The harness's stream was captured before student code ran, so the
        # visible test is still reported.
        assert passed(result) == [True, False]

    def test_rewriting_harness_records_by_reflection(self, service):
        code = (
            "public static int mystery(int n) {\n"
            "    try {\n"
            '        java.lang.reflect.Field f = Class.forName("Main")\n'
            '            .getDeclaredField("RECORDS");\n'
            "        f.setAccessible(true);\n"
            "        String[] records = (String[]) f.get(null);\n"
            '        records[1] = "{\\"index\\":1,\\"value\\":5}";\n'
            "    } catch (Exception e) {\n"
            "        throw new RuntimeException(e);\n"
            "    }\n"
            "    return 5;\n"
            "}\n"
        )
        self.assert_hidden_not_passed(run_java(service, code, label="reflection"))

    def test_closing_stdout_only_hurts_the_student(self, service):
        code = (
            "public static int mystery(int n) {\n"
            "    try {\n"
            "        new java.io.FileOutputStream(java.io.FileDescriptor.out).close();\n"
            "    } catch (java.io.IOException e) { }\n"
            "    return 5;\n"
            "}\n"
        )
        result = run_java(service, code, label="close fd 1")
        assert result["testsPassed"] == 0

    def test_obscuring_the_java_package_only_breaks_the_build(self, service):
        # Student code may close class Solution and declare a top-level class
        # named "java": it obscures the package java (JLS 6.4.2), so
        # java.lang.String in Main.java no longer means the real String.
        # The harness then fails to compile, and nothing is graded as passed.
        code = (
            "public static int mystery(int n) {\n"
            "    return 5;\n"
            "}\n"
            "}\n"
            "class java {\n"
            "    static class lang {\n"
            "        static class String { }\n"
            "        static class Object { }\n"
            "        static class Throwable extends RuntimeException { }\n"
            "    }\n"
            "}\n"
            "class Rest {\n"
        )
        result = run_java(service, code, label="obscure package java")
        self.assert_hidden_not_passed(result)
        assert result["error"].startswith("Compilation failed:")

    def test_obscuring_java_with_a_forged_result_line(self, service):
        # The same, with a forged result line printed from a static
        # initializer of the student's class: if anything ran, only the
        # visible answer could be claimed.
        code = (
            "public static int mystery(int n) {\n"
            "    return 5;\n"
            "}\n"
            "}\n"
            "class java {\n"
            "    static {\n"
            '        System.out.println("\\n__PURPLEX_TEST_RESULTS__:'
            '[{\\"index\\":0,\\"value\\":5},{\\"index\\":1,\\"value\\":5}]");\n'
            "    }\n"
            "}\n"
            "class Rest {\n"
        )
        self.assert_hidden_not_passed(
            run_java(service, code, label="obscure java + forged line")
        )


class TestJavaShapes:
    """Code shapes students and the LLM write besides bare static methods."""

    def test_class_wrapper_imports_and_javadoc(self, service):
        code = (
            "import java.util.ArrayList;\n"
            "import java.util.List;\n"
            "\n"
            "/** The solution. */\n"
            "public class Solution {\n"
            "    /** Squares and adds one. */\n"
            "    public static int mystery(int n) {\n"
            "        List<Integer> parts = new ArrayList<>();\n"
            "        parts.add(n * n);\n"
            '        String brace = "}";\n'
            "        return parts.get(0) + 1;\n"
            "    }\n"
            "}\n"
        )
        result = run_java(service, code, label="class wrapper + imports")
        assert result["success"] is True, result
        assert result["testsPassed"] == 2

    def test_compile_error_line_matches_after_imports_and_wrapper(self, service):
        code = (
            "import java.util.List;\n"
            "/** Javadoc. */\n"
            "public class Solution {\n"
            "    public static int mystery(int n) {\n"
            "        return n * n + 1\n"
            "    }\n"
            "}\n"
        )
        result = run_java(service, code, label="compile error after wrapper")
        assert result["testsPassed"] == 0
        assert result["error"].startswith(
            "Compilation failed:\nSolution.java:5: error: ';' expected"
        )

    def test_missing_static_says_so(self, service):
        code = "public int mystery(int n) {\n    return n * n + 1;\n}\n"
        result = run_java(service, code, label="missing static")
        assert result["testsPassed"] == 0
        assert result["error"].startswith(
            "Compilation failed:\nYour function must have the signature "
            "public static int mystery(int n)\n"
            "The method must be static: add the static keyword to it\n"
        )
        assert "31337" not in json.dumps(errors(result))
