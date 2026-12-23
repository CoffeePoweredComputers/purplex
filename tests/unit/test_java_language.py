"""The Java language entry and its sandbox runner (``languages/java.py``).

No JDK or Docker here: these tests check the registry entry, the generated
sources and argv, and the host side of a run with the container mocked. The
real compile-and-run tests are in tests/sandbox/test_java_sandbox.py.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings

from purplex.problems_app.handlers import get_handler, get_registered_types
from purplex.problems_app.languages import (
    JAVA,
    LANGUAGES,
    RunMode,
    get_language,
    java,
)
from purplex.problems_app.languages.base import HIDDEN_SIGNATURE_MISMATCH
from purplex.problems_app.languages.literals import LiteralError
from purplex.problems_app.services import docker_execution_service as des
from purplex.problems_app.services.docker_execution_service import (
    COMPILE_ERROR_MARKER,
    RESULT_MARKER,
    DockerExecutionService,
)

pytestmark = pytest.mark.unit

ADD = "public static int add(int a, int b) {\n    return a + b;\n}\n"
ADD_SIG = "def add(a: int, b: int) -> int"


class TestRegistryEntry:
    def test_registered_after_python(self):
        assert list(LANGUAGES) == ["python", "java", "c"]
        assert get_language("java") is JAVA

    def test_metadata(self):
        assert JAVA.label == "Java"
        assert JAVA.fence == "java"
        assert JAVA.comment_prefix == "//"
        assert JAVA.ace_mode == "java"
        assert JAVA.runner_key == "java"
        assert JAVA.supports_suggested_trace is False
        assert JAVA.build_sandbox_job is not None

    def test_selectable_for_code_types_only(self):
        supported = {
            problem_type
            for problem_type in get_registered_types()
            if "java" in get_handler(problem_type).SUPPORTED_LANGUAGES
        }
        assert supported == {
            "debug_fix",
            "eipl",
            "prompt",
            "probeable_code",
            "probeable_spec",
            "refute",
        }


class TestIdentifiers:
    @pytest.mark.parametrize("name", ["f", "addTwo", "_x", "snake_case", "a1"])
    def test_valid(self, name):
        assert JAVA.is_identifier(name)

    @pytest.mark.parametrize(
        "name",
        ["", "1a", "int", "class", "new", "true", "null", "_", "var", "yield"]
        + ["a-b", "a b", "café", "$x"],
    )
    def test_invalid(self, name):
        assert not JAVA.is_identifier(name)


class TestRenderSignature:
    @pytest.mark.parametrize(
        ("canonical", "rendered"),
        [
            (ADD_SIG, "public static int add(int a, int b)"),
            (
                "def f(xs: list[float], s: str, ok: bool) -> list[str]:",
                "public static String[] f(double[] xs, String s, boolean ok)",
            ),
            ("def g() -> List[bool]", "public static boolean[] g()"),
            ("def h(n: Integer) -> Number", "public static double h(int n)"),
        ],
    )
    def test_render(self, canonical, rendered):
        assert JAVA.render_signature(canonical) == rendered

    @pytest.mark.parametrize(
        ("canonical", "message"),
        [
            ("def f(x: int)", "return type"),
            ("def f(x: dict[str, int]) -> int", "Parameter x has type"),
            ("def f(x) -> int", "Parameter x has type 'Any'"),
            ("def f(x: list[list[int]]) -> int", "do not support"),
            ("def f(x: int) -> tuple", "The return value has type"),
            ("def f(new: int) -> int", "'new' cannot be used"),
            ("def f(*args: int) -> int", "'\\*args' cannot be used"),
            ("def class(x: int) -> int", "'class' cannot be used"),
            ("add(a: int) -> int", "Not a function signature"),
        ],
    )
    def test_rejected(self, canonical, message):
        with pytest.raises(ValueError, match=message):
            JAVA.render_signature(canonical)


class TestCodeHelpers:
    @pytest.mark.parametrize(
        ("code", "name"),
        [
            (ADD, "add"),
            ("static int f(int a) { return a; }", "f"),
            ("  public static final String[] split(String s) {", "split"),
            ("private static <T> List<T> copy(List<T> xs) {", "copy"),
            ("public static Map<String, Integer> counts(String s) {", "counts"),
            ("public static int[][] grid() {", "grid"),
            ("public int notStatic(int a) {", None),
            ("int add(int a) {", None),
            ("// comment\npublic static int f() {", "f"),
        ],
    )
    def test_extract_function_name(self, code, name):
        assert JAVA.extract_function_name(code) == name

    def test_defines_function(self):
        assert JAVA.defines_function(ADD, "add")
        assert JAVA.defines_function("class X {}\nstatic int add (int a) {}", "add")
        assert not JAVA.defines_function(ADD, "ad")
        assert not JAVA.defines_function("int add(int a) { return a; }", "add")
        assert not JAVA.defines_function("static int x = add(1);", "add")

    @pytest.mark.parametrize(
        "code",
        [
            "@Deprecated\npublic static int add(int a) {",
            "@Override public static int add(int a) {",
            '@SuppressWarnings("unchecked")\nstatic int add(int a) {',
            "@A @b.C(x = 1)\n@D\nprivate static int add(int a) {",
        ],
    )
    def test_annotated_methods(self, code):
        assert JAVA.defines_function(code, "add")
        assert JAVA.extract_function_name(code) == "add"
        assert JAVA.split_functions(code + "}") == [code + "}"]

    def test_annotation_is_not_a_static_method(self):
        assert not JAVA.defines_function("@Deprecated\nint add(int a) {", "add")
        assert not JAVA.defines_function("@add(1) static int x;", "add")

    def test_split_functions(self):
        text = (
            "Here you go:\n"
            "public static int a(int x) {\n    return x;\n}\n"
            "static boolean b() {\n    return true;\n}\n"
        )
        assert JAVA.split_functions(text) == [
            "public static int a(int x) {\n    return x;\n}",
            "static boolean b() {\n    return true;\n}",
        ]
        assert JAVA.split_functions("no methods here") == []

    def test_function_stub(self):
        assert JAVA.function_stub("f", "TODO") == (
            "public static ... f(...) {\n    // TODO\n}"
        )

    def test_no_host_syntax_check(self):
        assert JAVA.syntax_precheck("this is not java") is None

    def test_header_regex_is_not_slow_on_long_modifier_runs(self):
        code = "static " * 3000 + "x"
        assert JAVA.extract_function_name(code) is None
        assert not JAVA.defines_function(code, "f")

    def test_header_regex_is_not_slow_on_long_annotation_runs(self):
        for code in ("@a " * 3000 + "x", "@" + "a" * 20000 + " f(", "@a" * 5000):
            started = time.monotonic()
            assert JAVA.extract_function_name(code) is None
            assert not JAVA.defines_function(code, "f")
            assert JAVA.split_functions(code) == []
            assert time.monotonic() - started < 1


def build(code=ADD, name="add", signature=ADD_SIG, inputs=None):
    inputs = [[1, 2]] if inputs is None else inputs
    return JAVA.build_sandbox_job(code, name, signature, inputs)


def _has_unicode_escape(source: str) -> bool:
    """A backslash-u that javac would translate (odd run of backslashes)."""
    return re.search(r"(?<!\\)(?:\\\\)*\\u", source) is not None


class TestSandboxJob:
    def test_files_and_mode(self):
        job = build()
        assert job.student_file == "Solution.java"
        assert job.harness_file == "Main.java"
        assert job.mode is RunMode.SINGLE

    def test_student_code_starts_on_line_one(self):
        source = build().student_source
        first_line = source.splitlines()[0]
        assert first_line == (
            "import java.util.*; class Solution {public static int add(int a, int b) {"
        )
        # Line n of the submitted code is line n of Solution.java.
        assert source.splitlines()[1:3] == ADD.splitlines()[1:3]
        assert source.endswith("\n}\n")

    def test_trailing_line_comment_cannot_swallow_the_closing_brace(self):
        source = build(code=ADD + "// done").student_source
        assert source.endswith("// done\n}\n")

    def test_one_method_and_one_guarded_call_per_test(self):
        harness = build(inputs=[[1, 2], [3, 4], [5, 6]]).harness_source
        assert re.findall(r"static void (test\d+)\(\)", harness) == [
            "test0",
            "test1",
            "test2",
        ]
        for index in range(3):
            assert (
                f"try {{ test{index}(); }} catch (java.lang.Throwable ignored) {{ }}"
                in harness
            )
        assert "int result = Solution.add(3, 4);" in harness
        assert "private static final int COUNT = 3;" in harness

    def test_result_stream_and_exit_handling(self):
        harness = build().harness_source
        assert "new java.io.FileOutputStream(java.io.FileDescriptor.out)" in harness
        assert "addShutdownHook(new java.lang.Thread(Main::emit))" in harness
        assert harness.index("emit();\n") < harness.index("halt(0)")
        assert "System.out" not in harness

    def test_typed_arguments_and_return(self):
        harness = build(
            code="public static String[] f(double[] xs, String s, boolean b) {}",
            name="f",
            signature="def f(xs: list[float], s: str, b: bool) -> list[str]",
            inputs=[[[0.5, 2], 'a"b', True]],
        ).harness_source
        assert (
            "java.lang.String[] result = Solution.f("
            f'new double[] {{{(0.5).hex()}, {(2.0).hex()}}}, "a\\"b", true);'
        ) in harness

    def test_no_unicode_escapes_in_harness_for_ascii_inputs(self):
        harness = build(
            code="public static String f(String s) {}",
            name="f",
            signature="def f(s: str) -> str",
            inputs=[["\\u0022"], ['"'], ["\n"]],
        ).harness_source
        assert harness.isascii()
        assert not _has_unicode_escape(harness)

    def test_protocol_constants_match_the_service(self):
        assert java.RESULT_MARKER == des.RESULT_MARKER
        assert java.RECORD_MARKER == des.RECORD_MARKER
        assert java.MAX_RESULT_BYTES == des.MAX_RESULT_BYTES
        assert java.MAX_ERROR_CHARS == des.MAX_ERROR_CHARS
        harness = build().harness_source
        assert f'MARKER = "{des.RESULT_MARKER}";' in harness
        assert f'RECORD_MARKER = "{des.RECORD_MARKER}";' in harness

    def test_each_record_is_reported_when_its_test_finishes(self):
        harness = build().harness_source
        assert harness.count("report(") == 3  # definition, value(), error()
        assert "OUT.flush();" in harness[harness.index("void report(") :]

    def test_jvm_flags_match_the_cds_archive_build(self):
        """The javac archive is only used when these equal the Dockerfile's."""
        dockerfile = (
            Path(settings.BASE_DIR) / "docker" / "sandbox" / "Dockerfile"
        ).read_text()
        match = re.search(r'^ARG JAVAC_JVM_FLAGS="([^"]*)"', dockerfile, re.M)
        assert match is not None
        assert shlex.split(match.group(1)) == [f"-J{f}" for f in java.JVM_FLAGS]
        assert f"ArchiveClassesAtExit={java.CDS_ARCHIVE}" in dockerfile
        assert "-proc:none -g:none -encoding UTF-8" in dockerfile

    def test_commands(self):
        job = build()
        assert job.compile_argv == (
            "javac",
            *(f"-J{flag}" for flag in java.JVM_FLAGS),
            "-J-XX:SharedArchiveFile=/opt/purplex/cds/javac.jsa",
            "-proc:none",
            "-g:none",
            "-encoding",
            "UTF-8",
            "-d",
            ".",
            "Solution.java",
            "Main.java",
        )
        assert job.run_argv == ("java", *java.JVM_FLAGS, "-cp", ".", "Main")

    def test_wrong_input_count(self):
        with pytest.raises(LiteralError, match="Test 2 has 1 input"):
            build(inputs=[[1, 2], [1]])

    def test_input_that_does_not_fit_names_test_and_parameter(self):
        with pytest.raises(LiteralError, match="Test 1, parameter b: .*32-bit"):
            build(inputs=[[1, 2**31]])

    def test_unsupported_signature(self):
        with pytest.raises(ValueError, match="do not support"):
            build(signature="def add(a: dict, b: int) -> int")

    def test_invalid_function_name(self):
        with pytest.raises(ValueError, match="cannot be used"):
            build(name="int")

    def test_harness_too_large_for_argv(self):
        with pytest.raises(LiteralError, match="too large"):
            build(
                code="public static int f(String s) {}",
                name="f",
                signature="def f(s: str) -> int",
                inputs=[["x" * 70000], ["y" * 70000]],
            )

    def test_harness_too_large_for_argv_with_strings_java_accepts(self):
        with pytest.raises(LiteralError, match="characters of generated Java"):
            build(
                code="public static int f(String s) {}",
                name="f",
                signature="def f(s: str) -> int",
                inputs=[["x" * 60000], ["y" * 60000]],
            )


LIST_SIG = "def f(xs: list[int], ys: list[str], b: bool) -> int"


class TestClassFileLimits:
    """Inputs javac cannot compile are rejected before anything runs."""

    def build(self, xs, ys):
        return build(code="", name="f", signature=LIST_SIG, inputs=[[xs, ys, True]])

    def test_array_elements_up_to_the_limit(self):
        half = java.MAX_ARRAY_ELEMENTS_PER_TEST // 2
        self.build([1] * half, ["a"] * (java.MAX_ARRAY_ELEMENTS_PER_TEST - half))

    def test_too_many_array_elements_in_one_test(self):
        # 11000 ones made javac fail with "code too large" (40929 characters,
        # well under the argv limit).
        with pytest.raises(LiteralError, match="Test 1 has 11000 array elements"):
            self.build([1] * 10000, ["a"] * 1000)

    def test_limit_is_per_test(self):
        n = java.MAX_ARRAY_ELEMENTS_PER_TEST
        build(
            code="",
            name="f",
            signature=LIST_SIG,
            inputs=[[[1] * n, [], True], [[2] * n, [], False]],
        )

    def test_string_up_to_the_limit(self):
        build(
            code="",
            name="f",
            signature="def f(s: str) -> int",
            inputs=[["a" * java.MAX_STRING_BYTES]],
        )

    def test_string_too_long_for_a_constant(self):
        # javac: "constant string too long" (it rejects 65535 characters).
        with pytest.raises(LiteralError, match="Test 1, parameter s: .*65535 bytes"):
            build(
                code="",
                name="f",
                signature="def f(s: str) -> int",
                inputs=[["a" * 65535]],
            )

    @pytest.mark.parametrize(
        ("text", "size"),
        [
            ("a", 1),
            ("\0", 2),
            ("\u00e9", 2),
            ("\u0800", 3),
            ("\ud800", 3),
            ("\U0001f600", 6),
        ],
    )
    def test_modified_utf8_length(self, text, size):
        assert java._modified_utf8_length(text) == size

    def test_string_in_an_array_counts_its_modified_utf8_bytes(self):
        # 22000 characters of three bytes each: 66000 bytes.
        with pytest.raises(LiteralError, match="parameter ys: .*66000 bytes"):
            self.build([], ["ok", "\u0800" * 22000])

    def test_no_tests(self):
        harness = build(inputs=[]).harness_source
        assert "private static final int COUNT = 0;" in harness
        assert "static void test" not in harness


HIDDEN_INPUT = 918273


def javac_output(*blocks):
    return "\n".join(blocks)


HARNESS_ERROR = (
    "Main.java:180: error: incompatible types: possible lossy conversion"
    " from long to int\n"
    f"            int result = Solution.add({HIDDEN_INPUT}, 2);\n"
    "                                     ^"
)
HARNESS_ARITY_ERROR = (
    "Main.java:190: error: method add in class Solution cannot be applied to"
    " given types;\n"
    f"            int result = Solution.add({HIDDEN_INPUT}, 2);\n"
    "                                 ^\n"
    "  required: int\n"
    "  found:    int,int\n"
    "  reason: actual and formal argument lists differ in length"
)
STUDENT_ERROR = (
    "Solution.java:2: error: ';' expected\n    return a + b\n                ^"
)


class TestExplainCompileError:
    def explain(self, message):
        return JAVA.explain_compile_error(message, ADD_SIG)

    def test_student_errors_are_unchanged(self):
        message = javac_output(STUDENT_ERROR, "1 error")
        assert self.explain(message) == message

    def test_harness_error_names_the_signature_and_hides_inputs(self):
        explained = self.explain(javac_output(HARNESS_ERROR, "1 error"))
        assert explained == (
            "Your function must have the signature "
            "public static int add(int a, int b)\n"
            "error: incompatible types: possible lossy conversion from long to int\n"
            "1 error"
        )
        assert str(HIDDEN_INPUT) not in explained
        assert "Main.java" not in explained

    @pytest.mark.parametrize("error", [HARNESS_ERROR, HARNESS_ARITY_ERROR])
    def test_hidden_signature_is_not_stated(self, error):
        explained = JAVA.explain_compile_error(
            javac_output(STUDENT_ERROR, error, "2 errors"),
            ADD_SIG,
            reveal_signature=False,
        )
        assert explained == (f"{HIDDEN_SIGNATURE_MISMATCH}\n{STUDENT_ERROR}\n2 errors")

    def test_hidden_signature_with_a_method_that_is_not_static(self):
        message = javac_output(
            "Main.java:9: error: non-static method add(int,int) cannot be "
            "referenced from a static context",
            "1 error",
        )
        assert JAVA.explain_compile_error(message, ADD_SIG, reveal_signature=False) == (
            "The method must be static: add the static keyword to it\n1 error"
        )

    def test_details_kept_and_repeats_shown_once(self):
        explained = self.explain(
            javac_output(HARNESS_ARITY_ERROR, HARNESS_ARITY_ERROR, "2 errors")
        )
        assert str(HIDDEN_INPUT) not in explained
        assert explained.count("cannot be applied") == 1
        assert "  required: int\n  found:    int,int\n" in explained
        assert explained.endswith("2 errors")

    def test_mixed_errors_keep_the_students_excerpt(self):
        explained = self.explain(javac_output(STUDENT_ERROR, HARNESS_ERROR, "2 errors"))
        assert explained.startswith("Your function must have the signature")
        assert "Solution.java:2: error: ';' expected\n    return a + b\n" in explained
        assert str(HIDDEN_INPUT) not in explained

    @pytest.mark.parametrize(
        "diagnostic",
        [
            "Main.java:421: error: code too large for try statement",
            "Main.java:420: error: code too large",
            "Main.java:422: error: constant string too long",
            "Main.java:1: error: too many constants",
        ],
    )
    def test_class_file_limit_blames_the_inputs_not_the_student(self, diagnostic):
        message = javac_output(
            diagnostic,
            f"            int result = Solution.add({HIDDEN_INPUT}, 2);",
            "                                     ^",
            "1 error",
        )
        explained = self.explain(message)
        assert explained == (
            "The test inputs are too large for Java; the problem's tests must "
            "be changed (this is not an error in your code)"
        )
        assert "signature" not in explained
        assert str(HIDDEN_INPUT) not in explained

    def test_unrenderable_signature_falls_back_to_the_canonical_one(self):
        explained = JAVA.explain_compile_error(HARNESS_ERROR, "def add(a) -> int")
        assert explained.startswith(
            "Your function must have the signature def add(a) -> int\n"
        )


# --- Host side of a run, container mocked ----------------------------------------

SENTINEL_INT = 987654321
SENTINEL_STR = "expected-output-sentinel-7f3a"
SENTINEL_TESTS = [
    {"inputs": [1, 2], "expected_output": SENTINEL_INT},
    {"inputs": [3, 4], "expected_output": SENTINEL_STR},
    {"inputs": [5, 6], "expected_output": [SENTINEL_INT, SENTINEL_STR]},
]


@pytest.fixture
def service():
    settings_dict = {
        "MAX_EXECUTION_TIME": 5,
        "COMPILE_TIMEOUT": 10,
        "MAX_MEMORY": "256m",
        "MAX_CPU_PERCENT": 50,
        "DOCKER_IMAGE": "purplex/sandbox:2",
        "FORBIDDEN_IMPORTS": ["os"],
        "FORBIDDEN_BUILTINS": ["open"],
        "RATE_LIMIT_PER_MINUTE": 10,
        "LOG_EXECUTIONS": False,
        "POOL_ENABLED": False,
    }
    with (
        patch("docker.from_env", return_value=MagicMock()),
        patch.object(DockerExecutionService, "_ensure_image_exists"),
        patch.object(DockerExecutionService, "_init_pool"),
        patch.object(DockerExecutionService, "_start_health_monitor"),
        patch(
            "purplex.problems_app.services.docker_execution_service.settings"
        ) as settings_mock,
    ):
        settings_mock.CODE_EXECUTION = settings_dict
        svc = DockerExecutionService()
        svc.pool_enabled = False
    svc._check_rate_limit = MagicMock(return_value=True)
    yield svc
    svc._closed = True


def run_java(service, output, code=ADD, tests=SENTINEL_TESTS):
    with patch.object(service, "_execute_argv") as run_argv:
        run_argv.return_value = {"success": True, "output": output, "error": None}
        result = service.test_solution(
            code, "add", tests, language="java", signature=ADD_SIG
        )
    return result, run_argv


class TestServiceRoutesJava:
    def test_expected_outputs_never_reach_the_container(self, service):
        _, run_argv = run_java(service, "")
        run_argv.assert_called_once()
        argv = run_argv.call_args.args[0]
        assert argv[:3] == ["python", "-I", "-c"]
        for part in argv:
            assert str(SENTINEL_INT) not in part
            assert SENTINEL_STR not in part
        manifest = json.loads(argv[4])
        assert manifest["compile"] == list(java.COMPILE_ARGV)
        assert manifest["run"] == list(java.RUN_ARGV)
        assert manifest["mode"] == "single"
        assert manifest["test_count"] == 3
        assert "int result = Solution.add(5, 6);" in argv[6]

    def test_graded_on_the_host(self, service):
        output = (
            "\n"
            + RESULT_MARKER
            + json.dumps(
                [{"index": 0, "value": SENTINEL_INT}, {"index": 2, "error": "boom"}]
            )
        )
        result, _ = run_java(service, output)
        assert result["testsPassed"] == 1
        assert [row["isSuccessful"] for row in result["results"]] == [
            True,
            False,
            False,
        ]
        assert result["results"][2]["error"] == "boom"

    def test_compile_error_is_explained(self, service):
        output = "\n" + COMPILE_ERROR_MARKER + json.dumps(HARNESS_ERROR + "\n1 error")
        result, _ = run_java(service, output)
        assert result["testsPassed"] == 0
        assert result["error"].startswith(
            "Compilation failed:\nYour function must have the signature "
            "public static int add(int a, int b)\n"
        )
        assert str(HIDDEN_INPUT) not in json.dumps(result)

    def test_authoring_error_fails_every_test_without_running(self, service):
        tests = [{"inputs": [1, "two"], "expected_output": 3}]
        result, run_argv = run_java(service, "", tests=tests)
        run_argv.assert_not_called()
        assert result["success"] is False
        assert result["error"] == (
            "These tests cannot be run in Java: Test 1, parameter b: "
            "expected an int, got str 'two'"
        )
        assert result["results"][0]["error"] == result["error"]


needs_jdk = pytest.mark.skipif(
    shutil.which("javac") is None or shutil.which("java") is None,
    reason="JDK not found",
)


def run_java_through_driver(tmp_path, code, tests, run_timeout):
    """Compile and run a Java job the way the container does, on the host.

    The sandbox's javac flags need the image's CDS archive, so the host
    compiles with plain javac.
    """
    built = build(
        code=code,
        name="f",
        signature="def f(n: int) -> int",
        inputs=[test["inputs"] for test in tests],
    )
    manifest = {
        "student_file": built.student_file,
        "harness_file": built.harness_file,
        "compile": ["javac", "-d", ".", built.student_file, built.harness_file],
        "compile_timeout": 60,
        "run": ["java", "-cp", ".", "Main"],
        "run_timeout": run_timeout,
        "mode": built.mode.value,
        "test_count": len(tests),
    }
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            des.SANDBOX_DRIVER_SCRIPT,
            json.dumps(manifest),
            built.student_source,
            built.harness_source,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "LC_ALL": "C"},
    )
    assert completed.returncode == 0, completed.stderr
    records = des.parse_result_records(completed.stdout, len(tests))
    assert records is not None, completed.stdout[-2000:]
    return records


@needs_jdk
class TestWithHostJdk:
    def test_timeout_keeps_the_tests_that_ran_before_it(self, tmp_path):
        code = (
            "public static int f(int n) {\n"
            "    if (n == 2) {\n"
            '        throw new IllegalStateException("two");\n'
            "    }\n"
            "    while (n == 3) {\n"
            "    }\n"
            "    return n * 10;\n"
            "}\n"
        )
        tests = [{"inputs": [n], "expected_output": n * 10} for n in (1, 2, 3, 4)]
        records = run_java_through_driver(tmp_path, code, tests, run_timeout=4)
        assert records == {
            0: {"value": 10},
            1: {"error": "java.lang.IllegalStateException: two"},
            2: {"error": "Timed out after 4 seconds"},
            3: {"error": "Not run: the time limit was reached"},
        }
