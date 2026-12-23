"""The C language entry and its sandbox runner (``languages/c.py``).

No Docker here: these tests check the registry entry, the generated sources
and argv, the host side of a run with the container mocked, LLM prompts and
extraction for C. When gcc is installed on the host, the generated harness is
also compiled and run through the real driver. The real-container tests are
in tests/sandbox/test_c_sandbox.py.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings

from purplex.problems_app.handlers import get_handler, get_registered_types
from purplex.problems_app.languages import LANGUAGES, C, RunMode, c, get_language
from purplex.problems_app.languages.base import HIDDEN_SIGNATURE_MISMATCH
from purplex.problems_app.languages.literals import LiteralError
from purplex.problems_app.services import docker_execution_service as des
from purplex.problems_app.services import test_grading
from purplex.problems_app.services.ai_generation_service import (
    AITestGenerationService,
    _extract_variations,
    _variation_system_prompt,
)
from purplex.problems_app.services.docker_execution_service import (
    COMPILE_ERROR_MARKER,
    RESULT_MARKER,
    SANDBOX_DRIVER_SCRIPT,
    DockerExecutionService,
)
from purplex.problems_app.services.mock_openai import MockOpenAIClient
from purplex.problems_app.services.validation_service import (
    ProblemValidationService,
)
from tests.factories import EiplProblemFactory

pytestmark = pytest.mark.unit

ADD = "int add(int a, int b) {\n    return a + b;\n}\n"
ADD_SIG = "def add(a: int, b: int) -> int"


class TestRegistryEntry:
    def test_registered_after_java(self):
        assert list(LANGUAGES)[-1] == "c"
        assert get_language("c") is C

    def test_metadata(self):
        assert C.label == "C"
        assert C.fence == "c"
        assert C.comment_prefix == "//"
        assert C.ace_mode == "c_cpp"
        assert C.runner_key == "c"
        assert C.supports_suggested_trace is False
        assert C.build_sandbox_job is not None
        assert C.check_problem is not None

    def test_selectable_for_code_types_only(self):
        supported = {
            problem_type
            for problem_type in get_registered_types()
            if "c" in get_handler(problem_type).SUPPORTED_LANGUAGES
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
    @pytest.mark.parametrize("name", ["f", "_x", "countEvens", "snake_2", "Main"])
    def test_valid(self, name):
        assert C.is_identifier(name) is True

    @pytest.mark.parametrize(
        "name",
        ["", "2x", "café", "int", "return", "bool", "true", "NULL", "main", "a-b"],
    )
    def test_invalid(self, name):
        assert C.is_identifier(name) is False


class TestRenderSignature:
    @pytest.mark.parametrize(
        ("canonical", "rendered"),
        [
            ("def f(n: int) -> int", "int f(int n)"),
            ("def f() -> bool", "bool f(void)"),
            ("def f(x: float, b: bool) -> float", "double f(double x, bool b)"),
            ("def f(s: str) -> str", "char* f(const char* s)"),
            (
                "def total(xs: list[int]) -> int",
                "int total(const int* xs, int xs_len)",
            ),
            (
                "def f(xs: List[float], ws: list[str]) -> list[bool]",
                "bool* f(const double* xs, int xs_len, const char** ws, int ws_len, "
                "int* out_len)",
            ),
            ("def f(n: int) -> list[int]", "int* f(int n, int* out_len)"),
        ],
    )
    def test_render(self, canonical, rendered):
        assert C.render_signature(canonical) == rendered

    @pytest.mark.parametrize(
        ("canonical", "message"),
        [
            ("def f(n: int) -> list[str]", "cannot return a list of strings"),
            ("def f(d: dict) -> int", "do not support"),
            ("def f(n: int)", "need a return type"),
            ("def main(n: int) -> int", "cannot be used as a C function name"),
            ("def f(int: int) -> int", "cannot be used as a C parameter name"),
            ("def f(xs: list[int], xs_len: int) -> int", "collides"),
            ("def f(out_len: int) -> list[int]", "collides"),
            ("f(n)", "Not a function signature"),
        ],
    )
    def test_rejected(self, canonical, message):
        with pytest.raises(ValueError, match=message):
            C.render_signature(canonical)

    def test_out_len_is_only_reserved_for_list_returns(self):
        assert C.render_signature("def f(out_len: int) -> int") == "int f(int out_len)"


HELPER_AND_MAIN = (
    "#include <string.h>\n"
    "/* helper { */\n"
    "static int twice(int x) {\n"
    '    const char *brace = "}";\n'
    "    return 2 * x;\n"
    "}\n"
    "\n"
    "int quad(int x);  // prototype, not a definition\n"
    "\n"
    "int\n"
    "quad(int x)\n"
    "{\n"
    "    return twice(twice(x));\n"
    "}\n"
)


class TestCodeHelpers:
    def test_extract_function_name_is_the_last_definition(self):
        assert C.extract_function_name(HELPER_AND_MAIN) == "quad"
        assert C.extract_function_name(ADD) == "add"
        assert C.extract_function_name("int add(int a, int b);") is None
        assert C.extract_function_name("") is None

    def test_defines_function(self):
        assert C.defines_function(HELPER_AND_MAIN, "twice") is True
        assert C.defines_function(HELPER_AND_MAIN, "quad") is True
        assert C.defines_function(HELPER_AND_MAIN, "qua") is False
        assert C.defines_function("int add(int a, int b);", "add") is False
        assert C.defines_function("// int add(int a) { }\n", "add") is False
        assert C.defines_function('const char *s = "int add(int a) { }";', "add") is (
            False
        )
        assert (
            C.defines_function("int f(void) {\n    return add(1, 2);\n}\n", "add")
            is False
        )
        assert C.defines_function("#define add(a) { a }\n", "add") is False
        assert C.defines_function("char* add(const char* s) {}", "add") is True

    def test_split_functions_drops_prose(self):
        text = (
            "Here's the first version:\n\n"
            + ADD
            + "\nThis one (with a helper) adds twice:\n\n"
            "static int half(int x) { return x / 2; }\n"
            "int add(int a, int b) {\n    return half(2 * a) + b;\n}\n"
            "\nBoth return the sum.\n"
        )
        assert C.split_functions(text) == [
            ADD.strip(),
            "static int half(int x) { return x / 2; }",
            "int add(int a, int b) {\n    return half(2 * a) + b;\n}",
        ]

    def test_stubs(self):
        assert C.function_stub("f", "implementation 1") == (
            "... f(...) {\n    // implementation 1\n}"
        )
        assert C.signature_stub(
            "def total(xs: list[int]) -> int", "implementation"
        ) == ("int total(const int* xs, int xs_len) {\n    // implementation\n}")

    def test_no_host_syntax_check(self):
        assert C.syntax_precheck("int f( {") is None

    @pytest.mark.parametrize(
        "code",
        [
            "a(" * 20000,
            "int f(" + "x," * 30000 + ") {",
            "f(x) " * 12000,
            "/*" + "a(b) {" * 8000,
            "#" + "a(\\\n" * 10000,
        ],
        ids=["open-parens", "long-params", "calls", "comment", "macro"],
    )
    def test_scanning_is_fast_on_hostile_input(self, code):
        started = time.monotonic()
        C.extract_function_name(code)
        C.split_functions(code)
        assert time.monotonic() - started < 2


class TestFormatValue:
    @pytest.mark.parametrize(
        ("value", "text"),
        [
            (True, "true"),
            (None, "NULL"),
            (2.5, "2.5"),
            (float("nan"), "NAN"),
            (float("-inf"), "-INFINITY"),
            ('a"b', '"a\\"b"'),
            ("caf\u00e9 \U0001f600", '"caf\u00e9 \U0001f600"'),
            ("a\u200b\xa0\x7f\ud800", '"a\\u200b\\u00a0\\u007f\\ud800"'),
            ([1, 2], "{1, 2}"),
            ([], "{}"),
        ],
    )
    def test_values(self, value, text):
        assert C.format_value(value) == text


# --- Sandbox job ---------------------------------------------------------------


def job(signature=ADD_SIG, inputs=([1, 2],), code=ADD, name=None):
    function = name or signature.split()[1].split("(")[0]
    return C.build_sandbox_job(code, function, signature, [list(i) for i in inputs])


class TestSandboxJob:
    def test_files_mode_and_limits(self):
        built = job()
        assert built.student_file == "solution.c"
        assert built.harness_file == "main.c"
        assert built.student_source == ADD
        assert built.mode is RunMode.PER_TEST
        assert built.address_space_limit == c.ADDRESS_SPACE_LIMIT
        assert built.run_argv == ("./prog",)

    def test_compile_command(self):
        argv = c.COMPILE_ARGV
        assert argv[0] == "gcc"
        assert "-std=c11" in argv
        assert "-fno-diagnostics-show-caret" in argv
        # The declarations go in front of the student's file, which is its
        # own translation unit.
        assert argv[argv.index("-include") + 1] == "main.c"
        assert argv[-3:] == ("solution.c", "main.c", "-lm")
        for warning in (
            "implicit-function-declaration",
            "return-type",
            "return-local-addr",
        ):
            assert f"-Werror={warning}" in argv

    def test_declarations_part_comes_first_and_is_guarded(self):
        harness = job().harness_source
        head, _, rest = harness.partition("#else\n")
        assert head.startswith("#ifndef PURPLEX_DECLARATIONS\n")
        assert "int add(int a, int b);\n" in head
        for header in c.PRELUDE_HEADERS:
            assert f"#include <{header}>\n" in head
        assert harness.endswith("#endif\n")
        # Nothing about tests in the part compiled with the student's code.
        assert "purplex_test" not in head
        assert "purplex_test_0" in rest
        assert '#include "solution.c"' not in harness

    def test_one_process_per_test_dispatch(self):
        harness = job(inputs=([1, 2], [3, 4])).harness_source
        assert "int purplex_result = add(1, 2);" in harness
        assert "int purplex_result = add(3, 4);" in harness
        assert "case 0:\n        purplex_test_0();\n        return 2;" in harness
        assert "case 1:\n        purplex_test_1();" in harness
        assert "PURPLEX_RECORD_FD 3" in harness

    def test_arrays_strings_and_returned_arrays(self):
        harness = job(
            "def f(xs: list[int], ws: list[str], s: str) -> list[float]",
            inputs=([[], ["a", "b?"], "x"], [[-(2**31)], [], ""]),
        ).harness_source
        assert "static const int purplex_arg0[] = {0};" in harness
        assert 'static const char* purplex_arg1[] = {"a", "b\\077"};' in harness
        assert (
            "double* purplex_result = f(purplex_arg0, 0, purplex_arg1, 2, "
            '"x", &purplex_out_len);'
        ) in harness
        assert "static const int purplex_arg0[] = {(-2147483647 - 1)};" in harness
        assert "int purplex_out_len = PURPLEX_UNSET;" in harness
        assert "purplex_report_double_array(purplex_result, purplex_out_len);" in (
            harness
        )
        assert "free(purplex_result);" in harness

    def test_string_return_is_freed_after_the_report(self):
        harness = job("def f(n: int) -> str", inputs=([1],)).harness_source
        report = harness.index("purplex_report_string(purplex_result);")
        assert report < harness.index("free(purplex_result);", report)

    def test_failure_messages_need_no_escaping(self):
        # purplex_fail writes its message into JSON as is.
        harness = job("def f(n: int) -> list[int]", inputs=([1],)).harness_source
        calls = harness.count('purplex_fail("')
        plain = re.findall(r'purplex_fail\((?:"[^"\\\n]*"\s*)+\);', harness)
        assert calls > 5
        assert len(plain) == calls

    def test_protocol_constants_match_the_service(self):
        assert c.MAX_RESULT_BYTES == des.MAX_RESULT_BYTES

    def test_wrong_input_count(self):
        with pytest.raises(LiteralError, match="Test 1 has 1 input"):
            job(inputs=([1],))

    def test_input_that_does_not_fit_names_test_and_parameter(self):
        with pytest.raises(LiteralError, match="Test 2, parameter b: .*32-bit"):
            job(inputs=([1, 2], [1, 2**31]))

    def test_nul_in_an_input_string(self):
        with pytest.raises(LiteralError, match="Test 1, parameter s: .*NUL"):
            job("def f(s: str) -> int", inputs=(["a\0"],))

    def test_unsupported_signature(self):
        with pytest.raises(ValueError, match="list of strings"):
            job("def f(n: int) -> list[str]", inputs=([1],))

    def test_invalid_function_name(self):
        with pytest.raises(ValueError, match="cannot be used as a C function name"):
            C.build_sandbox_job(ADD, "main", ADD_SIG, [[1, 2]])

    def test_harness_too_large_for_argv(self):
        with pytest.raises(LiteralError, match="too large to run"):
            job("def f(s: str) -> int", inputs=(["é" * 40000],))


# --- Compile errors ---------------------------------------------------------------

# Real gcc 12 / ld output from the sandbox image (paths already stripped by
# the driver).
WRONG_SIGNATURE = (
    "solution.c:1:6: error: conflicting types for ‘mystery’; have ‘long int(int)’\n"
    "In file included from <command-line>:\n"
    "./main.c:12:5: note: previous declaration of ‘mystery’ with type ‘int(int)’"
)
MAIN_DEFINED = (
    "/usr/bin/ld: /tmp/ccWIFeFB.o: in function `main':\n"
    "main.c:(.text+0x35): multiple definition of `main'; "
    "/tmp/cc52jDnp.o:solution.c:(.text+0x3): first defined here\n"
    "collect2: error: ld returned 1 exit status"
)
UNDEFINED = (
    "/usr/bin/ld: /tmp/ccE1xtyB.o: in function `helper':\n"
    "solution.c:(.text+0x5): undefined reference to `mystery'\n"
    "/usr/bin/ld: /tmp/cc4uzWox.o: in function `main':\n"
    "main.c:(.text+0x72): undefined reference to `mystery'\n"
    "collect2: error: ld returned 1 exit status"
)
IMPLICIT = (
    "solution.c: In function ‘mystery’:\n"
    "solution.c:2:19: error: implicit declaration of function ‘isdigit’ "
    "[-Werror=implicit-function-declaration]\n"
    "solution.c:2:19: note: include ‘<ctype.h>’ or provide a declaration of "
    "‘isdigit’\n"
    "solution.c:3:1: error: control reaches end of non-void function "
    "[-Werror=return-type]\n"
    "cc1: some warnings being treated as errors"
)
SIG = "def mystery(n: int) -> int"


class TestExplainCompileError:
    def test_wrong_signature(self):
        assert C.explain_compile_error(WRONG_SIGNATURE, SIG) == (
            "Your function must have the signature int mystery(int n)\n"
            "solution.c:1:6: error: conflicting types for ‘mystery’; have "
            "‘long int(int)’\n"
            "previous declaration of ‘mystery’ with type ‘int(int)’"
        )

    def test_hidden_signature_is_not_stated(self):
        """The student's own declaration stays; what main.c declares does not."""
        explained = C.explain_compile_error(
            WRONG_SIGNATURE, SIG, reveal_signature=False
        )
        assert explained.startswith(HIDDEN_SIGNATURE_MISMATCH + "\n")
        assert "followed by its length" in explained
        assert "have ‘long int(int)’" in explained
        assert "int mystery(int n)" not in explained
        assert "‘int(int)’" not in explained
        assert C.explain_compile_error(UNDEFINED, SIG, reveal_signature=False) == (
            "Your code must define the function mystery"
        )

    def test_main_defined(self):
        assert C.explain_compile_error(MAIN_DEFINED, SIG) == (
            "Remove the main function from your code: the tests call mystery directly"
        )

    def test_function_not_defined(self):
        assert C.explain_compile_error(UNDEFINED, SIG) == (
            "Your code must define the function int mystery(int n)"
        )

    def test_students_own_errors_keep_their_lines(self):
        assert C.explain_compile_error(IMPLICIT, SIG) == "\n".join(
            IMPLICIT.splitlines()[1:4]
        )

    def test_plain_error_unchanged(self):
        message = "solution.c:2:21: error: expected ‘;’ before ‘}’ token"
        assert C.explain_compile_error(message, SIG) == message

    def test_unrenderable_signature_falls_back_to_the_canonical_one(self):
        assert C.explain_compile_error(UNDEFINED, "def mystery(d: dict) -> int") == (
            "Your code must define the function def mystery(d: dict) -> int"
        )


# --- Authoring checks --------------------------------------------------------------


class TestCheckProblem:
    def check(self, signature=ADD_SIG, name="add", reference=ADD, tests=None):
        tests = (
            tests if tests is not None else [{"inputs": [1, 2], "expected_output": 3}]
        )
        return ProblemValidationService.validate_language_definition(
            "c", signature, name, reference, tests
        )

    def test_valid_problem(self):
        assert self.check() == []

    def test_name_defaults_to_the_signature(self):
        assert self.check(name="") == []

    def test_string_array_return_is_refused(self):
        errors = self.check(signature="def f(n: int) -> list[str]", name="f")
        assert errors == [
            (
                "function_signature",
                "C problems cannot return a list of strings (list[str]); return "
                "a single str or a list of int, float or bool instead",
            )
        ]

    def test_reference_must_define_the_function(self):
        errors = self.check(reference="int add(int a, int b);\n")
        assert errors == [
            (
                "reference_solution",
                "The reference solution must define the function int add(int a, int b)",
            )
        ]

    def test_name_mismatch_and_keyword(self):
        assert self.check(name="sum")[0][0] == "function_name"
        assert "C keyword or main" in self.check(name="main")[0][1]

    def test_inputs_and_expected_outputs(self):
        errors = self.check(
            signature="def f(s: str) -> str",
            name="f",
            reference="char* f(const char* s) {\n    return strdup(s);\n}\n",
            tests=[
                {"inputs": ["a\0b"], "expected_output": "x"},
                {"inputs": ["ok"], "expected_output": "nul\0"},
                {"inputs": ["ok"], "expected_output": "\ud800"},
                {"inputs": ["ok"], "expected_output": 3},
            ],
        )
        assert [field for field, _ in errors] == ["test_cases"] * 4
        assert "Test 1, parameter s" in errors[0][1]
        assert errors[1][1] == (
            "Test 2, expected output: a C string cannot contain the NUL character"
        )
        assert "Test 3, expected output: " in errors[2][1]
        assert "surrogate" in errors[2][1]
        assert errors[3][1].startswith("Test 4, expected output: expected a str")


# --- Host side of a run, container mocked ------------------------------------------

SENTINEL_INT = 987654321
SENTINEL_STR = "expected-output-sentinel-c-51b2"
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


def run_c(service, output, code=ADD, tests=SENTINEL_TESTS):
    with patch.object(service, "_execute_argv") as run_argv:
        run_argv.return_value = {"success": True, "output": output, "error": None}
        result = service.test_solution(
            code, "add", tests, language="c", signature=ADD_SIG
        )
    return result, run_argv


class TestServiceRoutesC:
    def test_expected_outputs_never_reach_the_container(self, service):
        _, run_argv = run_c(service, "")
        run_argv.assert_called_once()
        argv = run_argv.call_args.args[0]
        assert argv[:3] == ["python", "-I", "-c"]
        for part in argv:
            assert str(SENTINEL_INT) not in part
            assert SENTINEL_STR not in part
        manifest = json.loads(argv[4])
        assert manifest["compile"] == list(c.COMPILE_ARGV)
        assert manifest["run"] == ["./prog"]
        assert manifest["mode"] == "per_test"
        assert manifest["test_count"] == 3
        assert manifest["address_space_limit"] == c.ADDRESS_SPACE_LIMIT
        assert "int purplex_result = add(5, 6);" in argv[6]

    def test_graded_on_the_host(self, service):
        output = (
            "\n"
            + RESULT_MARKER
            + json.dumps(
                [
                    {"index": 0, "value": SENTINEL_INT},
                    {"index": 1, "error": "Crashed (SIGSEGV)"},
                ]
            )
        )
        result, _ = run_c(service, output)
        assert result["testsPassed"] == 1
        assert [row["isSuccessful"] for row in result["results"]] == [
            True,
            False,
            False,
        ]
        assert result["results"][1]["error"] == "Crashed (SIGSEGV)"
        assert result["results"][0]["function_call"] == "add(1, 2)"

    def test_compile_error_is_explained(self, service):
        output = (
            "\n"
            + COMPILE_ERROR_MARKER
            + json.dumps(WRONG_SIGNATURE.replace("mystery", "add"))
        )
        result, _ = run_c(service, output)
        assert result["error"].startswith(
            "Compilation failed:\nYour function must have the signature "
            "int add(int a, int b)\n"
        )

    def test_authoring_error_fails_every_test_without_running(self, service):
        tests = [{"inputs": [1, "two"], "expected_output": 3}]
        result, run_argv = run_c(service, "", tests=tests)
        run_argv.assert_not_called()
        assert result["error"] == (
            "These tests cannot be run in C: Test 1, parameter b: "
            "expected an int, got str 'two'"
        )


# --- Compiled with the host's gcc, through the real driver -------------------------

needs_gcc = pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc not found")


def run_through_driver(tmp_path, code, signature, tests):
    """Compile and run a C job the way the container does, on the host."""
    name = signature.split()[1].split("(")[0]
    built = C.build_sandbox_job(
        code, name, signature, [test["inputs"] for test in tests]
    )
    manifest = {
        "student_file": built.student_file,
        "harness_file": built.harness_file,
        "compile": list(built.compile_argv),
        "compile_timeout": 60,
        "run": list(built.run_argv),
        "run_timeout": 30,
        "mode": built.mode.value,
        "test_count": len(tests),
        "address_space_limit": built.address_space_limit,
    }
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            SANDBOX_DRIVER_SCRIPT,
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
    return test_grading.grade(tests, records, name, C.format_value)


@needs_gcc
class TestWithHostGcc:
    def test_strings_round_trip(self, tmp_path):
        values = [
            'say "hi"',
            "trigraph ??/ ??= ??'",
            "\x01" + "23 and \x7f",
            "line\nbreak\ttab",
            "café \U0001f600",
            "",
        ]
        code = (
            "char* echo(const char* s) {\n"
            "    char *copy = malloc(strlen(s) + 1);\n"
            "    strcpy(copy, s);\n"
            "    return copy;\n"
            "}\n"
        )
        result = run_through_driver(
            tmp_path,
            code,
            "def echo(s: str) -> str",
            [{"inputs": [v], "expected_output": v} for v in values],
        )
        assert result["testsPassed"] == len(values), result["results"]

    def test_numbers_and_one_crash(self, tmp_path):
        code = (
            "double* scale(const double* xs, int xs_len, int k, int* out_len) {\n"
            "    if (k == 0) {\n"
            "        abort();\n"
            "    }\n"
            "    double *out = malloc(sizeof(double) * (xs_len + 1));\n"
            "    for (int i = 0; i < xs_len; i++) out[i] = xs[i] * k;\n"
            "    *out_len = xs_len;\n"
            "    return out;\n"
            "}\n"
        )
        result = run_through_driver(
            tmp_path,
            code,
            "def scale(xs: list[float], k: int) -> list[float]",
            [
                {
                    "inputs": [[0.1, -0.0, 1e300, 5e-324], 1],
                    "expected_output": [
                        0.1,
                        -0.0,
                        1e300,
                        5e-324,
                    ],
                },
                {"inputs": [[1.5], 0], "expected_output": [0.0]},
                {"inputs": [[], 3], "expected_output": []},
            ],
        )
        assert [row["isSuccessful"] for row in result["results"]] == [
            True,
            False,
            True,
        ]
        assert result["results"][1]["error"] == "Crashed (SIGABRT)"


# --- LLM prompt, extraction and mock ---------------------------------------------

COUNT_SIG = "def countEvens(nums: list[int]) -> int"
COUNT_RENDERED = "int countEvens(const int* nums, int nums_len)"
LOOP = (
    "int countEvens(const int* nums, int nums_len) {\n"
    "    int count = 0;\n"
    "    for (int i = 0; i < nums_len; i++) if (nums[i] % 2 == 0) count++;\n"
    "    return count;\n"
    "}"
)
WITH_HELPER = (
    "static int is_even(int n) { return n % 2 == 0; }\n"
    "\n"
    "int countEvens(const int* nums, int nums_len) {\n"
    "    int count = 0;\n"
    "    for (int i = 0; i < nums_len; i++) count += is_even(nums[i]);\n"
    "    return count;\n"
    "}"
)


def fenced(*blocks, tag="c"):
    return "\n\n".join(f"```{tag}\n{block}\n```" for block in blocks)


class TestCPrompt:
    def test_names_language_signature_and_rules(self):
        prompt = _variation_system_prompt("countEvens", 5, C, COUNT_SIG)
        assert "Create five different implementations of a function called " in prompt
        assert "countEvens in C based on" in prompt
        assert "Language: C\n" in prompt
        assert f"{COUNT_RENDERED}\n" in prompt
        for rule in c.PROMPT_RULES:
            assert rule in prompt
        assert "no main function" in prompt
        assert "<stdlib.h>" in prompt
        assert prompt.count(f"```c\n{COUNT_RENDERED} {{\n    // implementation ") == 5

    def test_rules_mention_the_calling_conventions(self):
        rules = " ".join(c.PROMPT_RULES)
        assert "malloc" in rules
        assert "*out_len" in rules

    def test_rules_forbid_null_for_an_empty_result(self):
        prompt = _variation_system_prompt("f", 5, C, "def f(s: str) -> str")
        assert "Never return NULL for an empty result" in prompt
        assert 'return an empty string ("" in memory from malloc)' in prompt

    @pytest.mark.parametrize("header", ["ctype.h", "float.h", "stdint.h"])
    def test_prompt_and_prelude_agree_on_common_headers(self, header):
        prompt = _variation_system_prompt("countEvens", 5, C, COUNT_SIG)
        assert f"<{header}>" in prompt
        head = job().harness_source.partition("#else\n")[0]
        assert f"#include <{header}>\n" in head


class TestCExtraction:
    def test_fenced_with_prose_and_tag_case(self):
        content = (
            "Here you go:\n\n"
            + fenced(LOOP)
            + "\n\nWith a helper:\n"
            + fenced(WITH_HELPER, tag="C")
        )
        assert _extract_variations(content, C, "countEvens") == [LOOP, WITH_HELPER]

    def test_usage_only_block_is_dropped(self):
        # An "example usage" block calls the function but defines nothing;
        # kept, it would count as a failed version and push a real one out.
        usage = 'int a[] = {1, 2, 4};\nprintf("%d\\n", countEvens(a, 3));'
        content = fenced(usage) + "\n\n" + fenced(LOOP, WITH_HELPER)
        assert _extract_variations(content, C, "countEvens") == [LOOP, WITH_HELPER]

    def test_unfenced_output_drops_the_prose(self):
        content = (
            "Version 1 uses a loop.\n\n"
            + LOOP
            + "\n\nVersion 2 is the same, isn't it?\n\n"
            + LOOP
            + "\n\nThat's all."
        )
        assert _extract_variations(content, C, "countEvens") == [LOOP, LOOP]


class TestCGeneration:
    def test_five_versions_from_a_fixed_answer(self):
        problem = EiplProblemFactory.build(
            c=True,
            function_name="countEvens",
            function_signature=COUNT_SIG,
            reference_solution=LOOP,
        )
        service = AITestGenerationService.__new__(AITestGenerationService)
        service.client = MagicMock()
        service.model_name = "test-model"
        content = fenced(LOOP, WITH_HELPER, LOOP, WITH_HELPER, LOOP)
        with (
            override_settings(USE_MOCK_OPENAI=False),
            patch.object(service, "_call_ai", return_value=content) as call,
        ):
            result = service.generate_eipl_variations(problem, "counts the evens")
        assert result["success"] is True, result["error"]
        assert result["variations"] == [LOOP, WITH_HELPER, LOOP, WITH_HELPER, LOOP]
        system = call.call_args.kwargs["messages"][0]["content"]
        assert COUNT_RENDERED in system
        assert "```c\n" in system

    def test_mock_returns_the_c_reference_once_per_stub(self):
        problem = EiplProblemFactory.build(c=True)
        with override_settings(USE_MOCK_OPENAI=True):
            service = AITestGenerationService()
            result = service.generate_eipl_variations(problem, "doubles its input")
        assert result["success"] is True, result["error"]
        reference = problem.reference_solution.strip()
        assert result["variations"] == [reference] + [
            f"// variation {i}\n{reference}" for i in range(2, 6)
        ]

    def test_mock_without_reference(self):
        prompt = _variation_system_prompt("f", 1, C, "def f(n: int) -> int")
        response = MockOpenAIClient().chat.completions.create(
            model="mock", messages=[{"role": "system", "content": prompt}]
        )
        assert response.choices[0].message.content == "```c\nvoid f(void) {\n}\n```"
