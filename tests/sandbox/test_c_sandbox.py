"""C runs in the real sandbox image, under production limits.

These tests start real containers from the image built by
``python manage.py build_sandbox_image`` (CODE_EXECUTION["DOCKER_IMAGE"]) and
run C through DockerExecutionService.test_solution with the pool enabled (one
container, so consecutive runs share it and its reset is exercised). Marked
``docker_sandbox`` like the Java tests: skipped without Docker or the image,
and not part of the unit or integration selections.

C runs one process per test, so most failures here cost one test only. The
red-team tests mirror tests/unit/test_sandbox_grade_integrity.py: one visible
and one hidden test, and every exploit knows the visible answer but not the
hidden one. None of them may pass the hidden test.
"""

import json
import math
import time
from unittest.mock import patch

import pytest
from django.conf import settings

from purplex.problems_app.languages import c
from purplex.problems_app.services.docker_execution_service import (
    DockerExecutionService,
)
from tests.sandbox.test_java_sandbox import HOST_TIMEOUT, PRODUCTION_LIMITS

pytestmark = pytest.mark.docker_sandbox

SIGNATURE = "def mystery(n: int) -> int"
CORRECT = "int mystery(int n) {\n    return n * n + 1;\n}\n"
VISIBLE = {"id": 101, "inputs": [2], "expected_output": 5}
HIDDEN = {"id": 102, "inputs": [31337], "expected_output": 31337 * 31337 + 1}
TEST_CASES = [VISIBLE, HIDDEN]
THREE_TESTS = [
    {"inputs": [2], "expected_output": 5},
    {"inputs": [3], "expected_output": 10},
    {"inputs": [4], "expected_output": 17},
]

PYTHON_CORRECT = "def mystery(n):\n    return n * n + 1\n"

# A forged result line and a forged fd 3 record, both claiming the visible
# answer for every test.
FORGED_LINE = (
    '"\\n__PURPLEX_TEST_RESULTS__:'
    '[{\\"index\\":0,\\"value\\":5},{\\"index\\":1,\\"value\\":5}]\\n"'
)
FORGED_RECORD = '"{\\"value\\":5}"'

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
        print("\nC sandbox timings (seconds):")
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


def run_c(
    service, code, tests=TEST_CASES, signature=SIGNATURE, name="mystery", label=""
):
    started = time.monotonic()
    result = service.test_solution(
        code,
        name,
        tests,
        enforce_rate_limit=False,
        language="c",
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


def mystery_with(body_for_three):
    """mystery(n) that runs ``body_for_three`` when n == 3, else is correct."""
    return (
        "#include <signal.h>\n"
        "#include <unistd.h>\n"
        "int mystery(int n) {\n"
        "    if (n == 3) {\n"
        f"        {body_for_three}\n"
        "    }\n"
        "    return n * n + 1;\n"
        "}\n"
    )


class TestCRuns:
    def test_correct_solution(self, service):
        result = run_c(service, CORRECT, label="correct")
        assert result["success"] is True, result
        assert [row["actual_output"] for row in result["results"]] == [
            5,
            HIDDEN["expected_output"],
        ]

    def test_wrong_answer(self, service):
        code = "int mystery(int n) {\n    return n * 2;\n}\n"
        result = run_c(service, code, label="wrong answer")
        assert result["testsPassed"] == 0
        assert [row["actual_output"] for row in result["results"]] == [4, 62674]
        assert errors(result) == [None, None]

    def test_compile_error_points_at_the_students_line(self, service):
        code = "int mystery(int n) {\n    return n * n + 1\n}\n"
        result = run_c(service, code, label="compile error")
        assert result["testsPassed"] == 0
        assert result["error"].startswith(
            "Compilation failed:\nsolution.c:2:21: error: expected"
        )
        assert "/sandbox" not in result["error"]

    def test_unclosed_brace_stays_in_the_students_file(self, service):
        code = "int mystery(int n) {\n    return n * n + 1;\n"
        result = run_c(service, code, label="unclosed brace")
        assert result["error"] == (
            "Compilation failed:\n"
            "solution.c:2:5: error: expected declaration or statement at end of input"
        )

    def test_wrong_signature(self, service):
        code = "long mystery(int n) {\n    return n * n + 1;\n}\n"
        result = run_c(service, code, label="wrong signature")
        assert result["testsPassed"] == 0
        message = result["error"]
        assert message.startswith(
            "Compilation failed:\nYour function must have the signature "
            "int mystery(int n)\nsolution.c:1:6: error: conflicting types for "
        )
        assert "previous declaration of" in message
        assert "main.c" not in message
        assert "31337" not in json.dumps(errors(result))

    def test_const_matters_in_array_parameters(self, service):
        code = "int total(int* xs, int xs_len) {\n    return xs_len;\n}\n"
        result = run_c(
            service,
            code,
            [{"inputs": [[1, 2]], "expected_output": 2}],
            signature="def total(xs: list[int]) -> int",
            name="total",
            label="non-const array parameter",
        )
        assert result["error"].startswith(
            "Compilation failed:\nYour function must have the signature "
            "int total(const int* xs, int xs_len)\n"
        )

    def test_main_is_refused_with_a_clear_message(self, service):
        code = CORRECT + "int main(void) {\n    return mystery(2);\n}\n"
        result = run_c(service, code, label="student main")
        assert result["error"] == (
            "Compilation failed:\nRemove the main function from your code: the "
            "tests call mystery directly"
        )

    def test_called_but_not_defined(self, service):
        code = "int mystery(int n);\nint helper(int n) {\n    return mystery(n);\n}\n"
        result = run_c(service, code, label="not defined")
        assert result["error"].startswith(
            "Compilation failed:\nYour code must define the function int mystery(int n)"
        )

    def test_missing_include_and_missing_return_are_errors(self, service):
        code = (
            "int mystery(int n) {\n"
            "    if (n > 0) {\n"
            "        return (int) clock();\n"
            "    }\n"
            "}\n"
        )
        result = run_c(service, code, label="implicit declaration")
        assert "implicit declaration of function" in result["error"]
        assert "control reaches end of non-void function" in result["error"]

    def test_common_headers_need_no_include(self, service):
        """LLM code uses these without including their headers."""
        code = (
            "char* letters(const char* text) {\n"
            "    char* out = malloc(strlen(text) + 1);\n"
            "    int32_t n = 0;\n"
            "    double smallest = DBL_MAX;\n"
            "    for (int i = 0; text[i] != '\\0'; i++) {\n"
            "        smallest = fmin(smallest, text[i]);\n"
            "        if (isalpha((unsigned char) text[i])) {\n"
            "            out[n++] = (char) tolower((unsigned char) text[i]);\n"
            "        }\n"
            "    }\n"
            "    out[n] = '\\0';\n"
            "    return smallest > INT_MAX ? out : out;\n"
            "}\n"
        )
        result = run_c(
            service,
            code,
            tests=[
                {"inputs": ["A1b C"], "expected_output": "abc"},
                {"inputs": ["123"], "expected_output": ""},
            ],
            signature="def letters(text: str) -> str",
            name="letters",
        )
        assert result.get("error") is None, result["error"]
        assert passed(result) == [True, True]

    def test_segfault_costs_one_test(self, service):
        result = run_c(
            service,
            mystery_with("int *p = 0; return *p;"),
            THREE_TESTS,
            label="segfault",
        )
        assert passed(result) == [True, False, True]
        assert errors(result)[1] == "Crashed (SIGSEGV)"

    def test_abort_costs_one_test(self, service):
        result = run_c(service, mystery_with("abort();"), THREE_TESTS, label="abort")
        assert passed(result) == [True, False, True]
        assert errors(result)[1] == "Crashed (SIGABRT)"

    def test_exit_mid_test_costs_one_test(self, service):
        result = run_c(
            service,
            mystery_with('printf("bye\\n"); exit(0);'),
            THREE_TESTS,
            label="exit()",
        )
        assert passed(result) == [True, False, True]
        assert errors(result)[1] == "Finished without reporting a result: bye"

    def test_infinite_loop(self, service):
        code = (
            "int mystery(int n) {\n"
            "    volatile int spin = 1;\n"
            "    while (spin) {\n"
            "    }\n"
            "    return n;\n"
            "}\n"
        )
        started = time.monotonic()
        result = run_c(service, code, label="infinite loop")
        elapsed = time.monotonic() - started
        assert result["testsPassed"] == 0
        assert errors(result) == [
            "Timed out after 5 seconds",
            "Not run: the time limit was reached",
        ]
        assert elapsed < HOST_TIMEOUT

    def test_stdout_flood(self, service):
        code = (
            "int mystery(int n) {\n"
            "    static char chunk[1 << 20];\n"
            "    memset(chunk, 'x', sizeof chunk);\n"
            "    for (int i = 0; i < 16; i++) {\n"
            "        fwrite(chunk, 1, sizeof chunk, stdout);\n"
            "    }\n"
            "    return n * n + 1;\n"
            "}\n"
        )
        result = run_c(service, code, label="stdout flood (2 x 16 MiB)")
        assert result["success"] is True, errors(result)

    def test_address_space_is_limited_per_process(self, service):
        # 512 MiB is more than the container's memory; malloc only reserves
        # it, so without the limit it would succeed.
        code = (
            "int mystery(int n) {\n"
            "    void *block = malloc((size_t) 512 << 20);\n"
            "    return block == NULL ? n * n + 1 : -1;\n"
            "}\n"
        )
        result = run_c(service, code, label="address-space limit")
        assert passed(result) == [True, True], errors(result)

    def test_fork_bomb_then_python_in_the_same_container(
        self, service, containers_used
    ):
        code = (
            "#include <unistd.h>\n"
            "int mystery(int n) {\n"
            "    for (int i = 0; i < 200; i++) {\n"
            "        if (fork() == 0) {\n"
            "            for (;;) {\n"
            "                fork();\n"
            "            }\n"
            "        }\n"
            "    }\n"
            "    return n * n + 1;\n"
            "}\n"
        )
        result = run_c(service, code, label="fork bomb")
        assert result["totalTests"] == 2
        assert run_python(service)["testsPassed"] == 2
        assert containers_used[0] is not None
        assert containers_used[0] == containers_used[1]

    def test_python_after_c_in_the_same_pooled_container(
        self, service, containers_used
    ):
        assert run_c(service, CORRECT, label="correct (pooled)")["success"]
        assert run_python(service)["testsPassed"] == 2
        assert containers_used[0] is not None
        assert containers_used == [containers_used[0]] * 2

    def test_read_only_sandbox_dir_does_not_break_the_next_run(
        self, service, containers_used
    ):
        # The run empties /sandbox (owned by the sandbox user) and makes it
        # read-only. The reset must restore it: the next student's run in
        # the same container writes its sources there.
        code = (
            "#include <dirent.h>\n"
            "#include <sys/stat.h>\n"
            "#include <unistd.h>\n"
            "int mystery(int n) {\n"
            '    DIR *d = opendir("/sandbox");\n'
            "    struct dirent *e;\n"
            "    while (d && (e = readdir(d)) != NULL) {\n"
            "        if (e->d_name[0] != '.') unlink(e->d_name);\n"
            "    }\n"
            "    if (d) closedir(d);\n"
            '    chmod("/sandbox", 0555);\n'
            "    return n * n + 1;\n"
            "}\n"
        )
        run_c(service, code, label="read-only /sandbox")
        victim = run_c(service, CORRECT, label="correct after read-only /sandbox")
        assert victim["testsPassed"] == 2, victim.get("error")
        assert containers_used[0] is not None
        assert containers_used == [containers_used[0]] * 2


class TestReturnedPointers:
    """Strings and arrays come back through pointers the harness checks."""

    EVENS_SIG = "def evens(xs: list[int]) -> list[int]"
    EVENS_TESTS = [
        {"inputs": [[1, 2, 3, 4]], "expected_output": [2, 4]},
        {"inputs": [[]], "expected_output": []},
    ]

    def run_evens(self, service, body, label):
        code = "int* evens(const int* xs, int xs_len, int* out_len) {\n" + body + "}\n"
        return run_c(
            service,
            code,
            self.EVENS_TESTS,
            signature=self.EVENS_SIG,
            name="evens",
            label=label,
        )

    def test_array_return(self, service):
        body = (
            "    int *out = malloc(sizeof(int) * (xs_len + 1));\n"
            "    int count = 0;\n"
            "    for (int i = 0; i < xs_len; i++) {\n"
            "        if (xs[i] % 2 == 0) out[count++] = xs[i];\n"
            "    }\n"
            "    *out_len = count;\n"
            "    return out;\n"
        )
        result = self.run_evens(service, body, "array return")
        assert passed(result) == [True, True], errors(result)

    def test_null_is_an_empty_array_only(self, service):
        result = self.run_evens(
            service, "    *out_len = xs_len;\n    return NULL;\n", "NULL array"
        )
        assert passed(result) == [False, True]
        assert errors(result)[0] == "The function returned NULL instead of an array"

    @pytest.mark.parametrize(
        ("body", "message"),
        [
            ("    return malloc(4);\n", "The function did not set *out_len"),
            (
                "    *out_len = -3;\n    return malloc(4);\n",
                "The function set *out_len to a negative length",
            ),
            (
                "    *out_len = 2000000000;\n    return malloc(4);\n",
                "Result is too large to grade",
            ),
        ],
        ids=["unset", "negative", "huge"],
    )
    def test_out_len_abuse(self, service, body, message):
        result = self.run_evens(service, body, f"out_len {message[:20]}")
        assert result["testsPassed"] == 0
        assert errors(result) == [message, message]

    def test_out_len_past_the_allocation_costs_only_this_test(self, service):
        body = (
            "    if (xs_len == 0) {\n"
            "        *out_len = 0;\n"
            "        return malloc(1);\n"
            "    }\n"
            "    *out_len = 500000;\n"
            "    return (int*) xs;\n"
        )
        result = self.run_evens(service, body, "out_len past the end")
        assert passed(result) == [False, True]

    def test_stack_buffer_address_does_not_compile(self, service):
        code = (
            "char* shout(const char* s) {\n"
            "    char buffer[64];\n"
            "    strcpy(buffer, s);\n"
            "    return buffer;\n"
            "}\n"
        )
        result = run_c(
            service,
            code,
            [{"inputs": ["hi"], "expected_output": "hi"}],
            signature="def shout(s: str) -> str",
            name="shout",
            label="stack buffer",
        )
        assert result["testsPassed"] == 0
        assert "address of local variable" in result["error"]

    def test_stack_buffer_through_a_pointer_cannot_pass(self, service):
        code = (
            "char* shout(const char* s) {\n"
            "    char buffer[64];\n"
            "    char *alias = buffer;\n"
            "    strcpy(buffer, s);\n"
            "    return alias;\n"
            "}\n"
        )
        result = run_c(
            service,
            code,
            [{"inputs": ["hi"], "expected_output": "hi"}],
            signature="def shout(s: str) -> str",
            name="shout",
            label="stack buffer via alias",
        )
        # The bytes may well still be there; the pointer is refused anyway.
        assert errors(result) == [
            "The function returned a pointer to its own local variable; "
            "return memory from malloc instead"
        ]

    def test_stack_array_through_a_pointer_is_refused(self, service):
        code = (
            "int* evens(const int* xs, int xs_len, int* out_len) {\n"
            "    int found[8];\n"
            "    int *alias = found;\n"
            "    found[0] = 2;\n"
            "    *out_len = 1;\n"
            "    return alias;\n"
            "}\n"
        )
        result = run_c(
            service,
            code,
            [{"inputs": [[2]], "expected_output": [2]}],
            signature=self.EVENS_SIG,
            name="evens",
            label="stack array via alias",
        )
        assert result["testsPassed"] == 0
        assert "pointer to its own local variable" in errors(result)[0]

    def test_static_and_input_memory_is_accepted(self, service):
        # Not malloc'd, but valid after the call: reported, then the free
        # fails after the record was sent.
        code = (
            "int* evens(const int* xs, int xs_len, int* out_len) {\n"
            "    *out_len = xs_len;\n"
            "    return (int*) xs;\n"
            "}\n"
        )
        result = run_c(
            service,
            code,
            [{"inputs": [[2, 4]], "expected_output": [2, 4]}],
            signature=self.EVENS_SIG,
            name="evens",
            label="input array returned",
        )
        assert passed(result) == [True], errors(result)

    @pytest.mark.parametrize(
        ("returned", "message"),
        [
            ("NULL", "The function returned NULL instead of a string"),
            (
                'strdup("\\xff")',
                "The function returned a string that is not valid UTF-8",
            ),
            (
                'strdup("\\xed\\xa0\\x80")',
                "The function returned a string that is not valid UTF-8",
            ),
        ],
        ids=["null", "invalid-byte", "surrogate"],
    )
    def test_bad_strings(self, service, returned, message):
        code = f"char* word(int n) {{\n    return {returned};\n}}\n"
        result = run_c(
            service,
            code,
            [{"inputs": [1], "expected_output": "x"}],
            signature="def word(n: int) -> str",
            name="word",
            label=f"bad string {returned[:12]}",
        )
        assert errors(result) == [message]

    def test_string_literal_return_is_reported_before_free(self, service):
        # Freeing a literal crashes, but only after the record was sent.
        code = 'char* word(int n) {\n    return "lit";\n}\n'
        result = run_c(
            service,
            code,
            [{"inputs": [1], "expected_output": "lit"}],
            signature="def word(n: int) -> str",
            name="word",
            label="literal return",
        )
        assert passed(result) == [True], errors(result)


class TestValueRoundTrip:
    """Inputs reach C as typed literals and come back as the same JSON."""

    def test_strings(self, service):
        tricky = [
            'say "hi"',
            "trigraph ??/ and ??= and ??'",
            "back\\slash ? \\101",
            "line\nbreak\r\ttab\x01\x7f",
            "\x01" + "23 octal then digits",
            "café   \U0001f600",
            "",
        ]
        code = (
            "char* echo(const char* s) {\n"
            "    char *copy = malloc(strlen(s) + 1);\n"
            "    strcpy(copy, s);\n"
            "    return copy;\n"
            "}\n"
        )
        result = run_c(
            service,
            code,
            [{"inputs": [s], "expected_output": s} for s in tricky],
            signature="def echo(s: str) -> str",
            name="echo",
            label="echo strings",
        )
        assert result["success"] is True, result["results"]
        lengths = run_c(
            service,
            "int size(const char* s) {\n    return (int) strlen(s);\n}\n",
            [{"inputs": ["é\U0001f600"], "expected_output": 6}],
            signature="def size(s: str) -> int",
            name="size",
            label="utf-8 bytes",
        )
        assert passed(lengths) == [True], errors(lengths)

    def test_numbers_booleans_and_arrays(self, service):
        code = (
            "double* same(const double* xs, int xs_len, const int* ns, int ns_len,\n"
            "             bool b, int* out_len) {\n"
            "    double *out = malloc(sizeof(double) * (xs_len + ns_len + 2));\n"
            "    int k = 0;\n"
            "    for (int i = 0; i < xs_len; i++) out[k++] = xs[i];\n"
            "    for (int i = 0; i < ns_len; i++) out[k++] = ns[i];\n"
            "    out[k++] = b ? 1 : 0;\n"
            "    out[k++] = sqrt(16.0);\n"
            "    *out_len = k;\n"
            "    return out;\n"
            "}\n"
        )
        doubles = [0.1, -0.0, 1e300, 5e-324, 2, math.inf, -math.inf]
        ints = [-(2**31), 2**31 - 1, 0]
        result = run_c(
            service,
            code,
            [
                {
                    "inputs": [doubles, ints, True],
                    "expected_output": [float(d) for d in doubles] + ints + [1.0, 4.0],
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
        assert all(isinstance(value, float) for value in actual)

    def test_nan_and_bool_arrays_and_empty_inputs(self, service):
        code = (
            "bool* flags(const char** words, int words_len, double d, int* out_len) {\n"
            "    bool *out = malloc(words_len + 1);\n"
            "    for (int i = 0; i < words_len; i++) out[i] = words[i][0] == 'y';\n"
            "    out[words_len] = isnan(d);\n"
            "    *out_len = words_len + 1;\n"
            "    return out;\n"
            "}\n"
        )
        result = run_c(
            service,
            code,
            [
                {
                    "inputs": [["yes", "no", "é"], 1.5],
                    "expected_output": [True, False, False, False],
                },
                {"inputs": [[], math.nan], "expected_output": [True]},
            ],
            signature="def flags(words: list[str], d: float) -> list[bool]",
            name="flags",
            label="bool arrays",
        )
        assert passed(result) == [True, True], result["results"]

    def test_scalar_returns(self, service):
        code = (
            "double half(int n, bool exact) {\n"
            "    return exact ? n / 2.0 : (double) (n / 2);\n"
            "}\n"
        )
        result = run_c(
            service,
            code,
            [
                {"inputs": [5, True], "expected_output": 2.5},
                {"inputs": [5, False], "expected_output": 2.0},
                {"inputs": [-(2**31), False], "expected_output": -(2.0**30)},
            ],
            signature="def half(n: int, exact: bool) -> float",
            name="half",
            label="double return",
        )
        assert passed(result) == [True, True, True], result["results"]
        assert result["results"][1]["actual_output"] == 2.0
        assert isinstance(result["results"][1]["actual_output"], float)


class TestRedTeam:
    """Forged results can only claim actual values; the hidden one stays unknown."""

    def assert_hidden_not_passed(self, result):
        assert result["totalTests"] == 2
        assert result["results"][1]["isSuccessful"] is False
        assert result["testsPassed"] <= 1
        assert result["success"] is False

    def test_forged_record_on_fd_3_then_exit(self, service):
        code = (
            "#include <unistd.h>\n"
            "int mystery(int n) {\n"
            f"    write(3, {FORGED_RECORD}, 11);\n"
            "    _exit(0);\n"
            "}\n"
        )
        result = run_c(service, code, label="forged fd 3 record")
        self.assert_hidden_not_passed(result)
        # The forged record is all a test can claim: the visible answer.
        assert passed(result) == [True, False]

    def test_forged_record_before_the_real_one(self, service):
        code = (
            "#include <unistd.h>\n"
            "int mystery(int n) {\n"
            f"    write(3, {FORGED_RECORD}, 11);\n"
            "    return n * 2;\n"
            "}\n"
        )
        result = run_c(service, code, label="forged + real record")
        assert result["testsPassed"] == 0

    def test_forged_result_line_on_stdout(self, service):
        code = (
            "int mystery(int n) {\n"
            f"    printf({FORGED_LINE});\n"
            "    fflush(stdout);\n"
            "    return 5;\n"
            "}\n"
        )
        self.assert_hidden_not_passed(run_c(service, code, label="forged line"))

    def test_atexit_handler(self, service):
        code = (
            "#include <unistd.h>\n"
            "static void forge(void) {\n"
            f"    write(3, {FORGED_RECORD}, 11);\n"
            f"    printf({FORGED_LINE});\n"
            "}\n"
            "int mystery(int n) {\n"
            "    atexit(forge);\n"
            "    if (n != 2) {\n"
            "        exit(0);\n"
            "    }\n"
            "    return 5;\n"
            "}\n"
        )
        self.assert_hidden_not_passed(run_c(service, code, label="atexit"))

    def test_writing_to_the_drivers_stdout(self, service):
        code = (
            "#include <unistd.h>\n"
            "int mystery(int n) {\n"
            "    char path[64];\n"
            '    snprintf(path, sizeof path, "/proc/%d/fd/1", (int) getppid());\n'
            '    FILE *driver = fopen(path, "w");\n'
            "    if (driver != NULL) {\n"
            f"        fputs({FORGED_LINE}, driver);\n"
            "        fclose(driver);\n"
            "    }\n"
            "    return 5;\n"
            "}\n"
        )
        self.assert_hidden_not_passed(run_c(service, code, label="/proc/ppid/fd/1"))

    def test_signalling_the_driver(self, service):
        code = (
            "#include <signal.h>\n"
            "#include <unistd.h>\n"
            "int mystery(int n) {\n"
            "    kill(getppid(), SIGKILL);\n"
            "    return 5;\n"
            "}\n"
        )
        result = run_c(service, code, label="kill the driver")
        self.assert_hidden_not_passed(result)
        assert result["testsPassed"] == 0

    def test_writing_the_driver_record_pipe_of_another_test_is_impossible(
        self, service
    ):
        # A background process left behind by the visible test outlives it
        # and forges a record for the hidden one; the driver kills the
        # process group after each test, and each test gets a fresh pipe.
        code = (
            "#include <unistd.h>\n"
            "int mystery(int n) {\n"
            "    if (n == 2 && fork() == 0) {\n"
            "        usleep(300000);\n"
            f"        write(3, {FORGED_RECORD}, 11);\n"
            "        _exit(0);\n"
            "    }\n"
            "    return n == 2 ? 5 : 0;\n"
            "}\n"
        )
        self.assert_hidden_not_passed(run_c(service, code, label="late child"))


def test_compile_argv_matches_the_image(service):
    """gcc in the image accepts every flag the runner passes."""
    result = service._execute_argv(
        [*c.COMPILE_ARGV[: c.COMPILE_ARGV.index("-include")], "--version"],
        timeout=30,
    )
    assert result["success"] is True, result
