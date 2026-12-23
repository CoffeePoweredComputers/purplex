"""Java and C oracles in the real sandbox image, under production limits.

Everything goes through OracleService.call: compiled on the first call of a
reference solution, from the Redis cache afterwards. See test_java_sandbox.py
for how these tests are selected.
"""

import random
import struct
import time
from unittest.mock import patch

import pytest

from purplex.problems_app.services import oracle_service
from purplex.problems_app.services.oracle_service import COMPILE_ERROR, OracleService
from purplex.utils.redis_client import get_rate_limit_client

pytestmark = [pytest.mark.docker_sandbox, pytest.mark.usefixtures("docker_oracle")]

LANGUAGES = ["java", "c"]


class Runs:
    """The archives given to each sandbox run, and what each run compiled."""

    def __init__(self):
        self.given = []
        self.compiled = []


@pytest.fixture(autouse=True)
def runs(docker_oracle):
    """Records the sandbox runs, and removes the cache entries of the test."""
    oracle_service._compile_errors.clear()
    seen = Runs()
    keys = set()
    run_call, store = docker_oracle.run_call, oracle_service._store_archive

    def recording(job, text, *, run_timeout, archive=None):
        result = run_call(job, text, run_timeout=run_timeout, archive=archive)
        seen.given.append(archive)
        seen.compiled.append(result.archive)
        return result

    def storing(key, archive):
        keys.add(key)
        store(key, archive)

    with (
        patch.object(docker_oracle, "run_call", side_effect=recording),
        patch.object(oracle_service, "_store_archive", side_effect=storing),
    ):
        yield seen
    if keys:
        get_rate_limit_client().delete(*keys)


def ask(language, code, signature, **args):
    return OracleService.call(code, "f", args, language=language, signature=signature)


def typed(value):
    """Tells 1, 1.0 and True apart, and 0.0 and -0.0."""
    if isinstance(value, list):
        return [typed(item) for item in value]
    return (type(value).__name__, repr(value))


# type: (Java type, C type, values)
SCALARS = {
    "int": ("int", "int", [0, -1, 2**31 - 1, -(2**31)]),
    "float": (
        "double",
        "double",
        [0.0, -0.0, 0.1, -2.5, 3.0, 1e308, 5e-324, 1 / 3, 1e22],
    ),
    "bool": ("boolean", "bool", [True, False]),
    "str": ("String", "char *", ["", "abc", "h\u00e9 \U0001f600", "a b\tc"]),
}

C_REVERSED = """
#include <stdlib.h>
#include <string.h>
{item} *f(const {item} *xs, int n, int *out_len) {{
    {item} *copy = malloc((n + 1) * sizeof *copy);
    for (int i = 0; i < n; i++) copy[i] = xs[n - 1 - i];
    *out_len = n;
    return copy;
}}
"""


def c_reversed_list(kind):
    return C_REVERSED.format(item=SCALARS[kind][1])


def java_reversed_list(kind):
    item = SCALARS[kind][0]
    return (
        f"public static {item}[] f({item}[] xs) {{\n"
        f"    {item}[] out = new {item}[xs.length];\n"
        "    for (int i = 0; i < xs.length; i++) out[i] = xs[xs.length - 1 - i];\n"
        "    return out;\n}"
    )


class TestValues:
    @pytest.mark.parametrize("language", LANGUAGES)
    @pytest.mark.parametrize("kind", SCALARS)
    def test_scalars(self, language, kind, runs):
        java_type, c_type, values = SCALARS[kind]
        code = {
            "java": f"public static {java_type} f({java_type} x) {{ return x; }}",
            "c": f"{c_type} f({'const ' * (kind == 'str')}{c_type} x) "
            f"{{ return ({c_type}) x; }}",
        }[language]
        for value in values:
            outcome = ask(language, code, f"def f(x: {kind}) -> {kind}", x=value)
            assert outcome["ok"], outcome
            assert typed(outcome["result"]) == typed(value)
        assert runs.given[0] is None
        assert all(archive is not None for archive in runs.given[1:])

    # A C function cannot return a list of strings.
    @pytest.mark.parametrize(
        ("language", "kind"),
        [
            (language, kind)
            for language in LANGUAGES
            for kind in SCALARS
            if (language, kind) != ("c", "str")
        ],
    )
    def test_lists(self, language, kind):
        code = {"java": java_reversed_list, "c": c_reversed_list}[language](kind)
        signature = f"def f(xs: list[{kind}]) -> list[{kind}]"
        values = SCALARS[kind][2]
        for value in (values, values[:1], []):
            outcome = ask(language, code, signature, xs=value)
            assert outcome["ok"], outcome
            assert typed(outcome["result"]) == typed(value[::-1])

    @pytest.mark.parametrize(
        ("language", "code"),
        [
            (
                "java",
                "public static String f(int a, double b, boolean c, String d, int[] e,"
                ' String[] g) {\n    return a + "|" + b + "|" + c + "|" + d + '
                '"|" + e.length + "|" + String.join(",", g);\n}',
            ),
            (
                "c",
                "#include <stdio.h>\n#include <stdlib.h>\n#include <stdbool.h>\n"
                "char *f(int a, double b, bool c, const char *d, const int *e, int e_len,"
                " const char **g, int g_len) {\n    char *out = malloc(200);\n"
                '    snprintf(out, 200, "%d|%.1f|%s|%s|%d|%s,%s", a, b, '
                'c ? "true" : "false", d, e_len, g[0], g[1]);\n    return out;\n}',
            ),
        ],
    )
    def test_every_argument_reaches_its_parameter(self, language, code):
        outcome = ask(
            language,
            code,
            "def f(a: int, b: float, c: bool, d: str, e: list[int], g: list[str])"
            " -> str",
            g=["x", "y"],
            e=[7, 8, 9],
            d="s",
            c=True,
            b=2,
            a=-1,
        )
        assert outcome == {"ok": True, "result": "-1|2.0|true|s|3|x,y"}


HOSTILE = [
    '"',
    "'",
    "\\",
    '\\"',
    "\\\\",
    "\\u0022",
    "\\u0022); System.exit(1); //",
    "*/",
    "/*",
    "//",
    "??/",
    "??/\n",
    "%s%n%d",
    "\n",
    "\r\n",
    "a\nb\n",
    "\x01\x7f\x1b[0m",
    "\u2028\u2029\x85",
    "\ufeff\ufffd",
    "\u4f60\u597d",
    "\U0001f468\u200d\U0001f469",
    '"; system("id"); //',
    "$(id) `id` ${HOME}",
    '{"error":"x"}',
    "__PURPLEX_RESULT__:[]",
    " leading and trailing ",
    "0",
    "z" * 9_000,
]


def fuzzed_strings(count=60):
    rng = random.Random(278)
    alphabet = "\"'\\/*?u0022nx{}%$`\n\r\t \x01\x7f\u00e9\u2028\u4f60\U0001f600aZ9;"
    return [
        "".join(rng.choice(alphabet) for _ in range(rng.randrange(40)))
        for _ in range(count)
    ]


JAVA_ECHO = "public static String f(String x) { return x; }"
C_ECHO = "char *f(const char *x) { return (char *) x; }"
C_JOIN = """
char *f(const char **xs, int n) {
    size_t size = 1;
    for (int i = 0; i < n; i++) size += strlen(xs[i]) + 1;
    char *out = calloc(size, 1);
    for (int i = 0; i < n; i++) { strcat(out, xs[i]); strcat(out, "|"); }
    return out;
}
"""


class TestHostileStrings:
    ONE = "def f(x: str) -> str"

    @pytest.mark.parametrize("text", HOSTILE, ids=range(len(HOSTILE)))
    @pytest.mark.parametrize(
        ("language", "code"), [("java", JAVA_ECHO), ("c", C_ECHO)], ids=LANGUAGES
    )
    def test_round_trip(self, language, code, text):
        assert ask(language, code, self.ONE, x=text) == {"ok": True, "result": text}

    def test_fuzzed_lists(self):
        for batch in (HOSTILE[:-1], fuzzed_strings()):
            outcome = ask(
                "java",
                java_reversed_list("str"),
                "def f(xs: list[str]) -> list[str]",
                xs=batch,
            )
            assert outcome == {"ok": True, "result": batch[::-1]}
            outcome = ask("c", C_JOIN, "def f(xs: list[str]) -> str", xs=batch)
            assert outcome == {"ok": True, "result": "|".join([*batch, ""])}

    def test_nul(self):
        assert ask("java", JAVA_ECHO, self.ONE, x="a\0b")["result"] == "a\0b"
        assert ask("c", C_ECHO, self.ONE, x="a\0b")["error_type"] == "InvalidInput"

    @pytest.mark.parametrize("language", LANGUAGES)
    def test_random_floats_are_exact(self, language):
        rng = random.Random(278)
        values = []
        while len(values) < 200:
            (value,) = struct.unpack(">d", rng.randbytes(8))
            if value - value == 0:
                values.append(value)
        code = {"java": java_reversed_list, "c": c_reversed_list}[language]("float")
        outcome = ask(
            language, code, "def f(xs: list[float]) -> list[float]", xs=values
        )
        assert typed(outcome["result"]) == typed(values[::-1])


class TestFailures:
    INT = "def f(x: int) -> int"

    @pytest.mark.parametrize(
        ("body", "error_type", "error"),
        [
            ("return 1 / x;", "ArithmeticException", "/ by zero"),
            (
                "int[] a = new int[1]; return a[x + 5];",
                "ArrayIndexOutOfBoundsException",
                "Index 5",
            ),
            (
                'throw new IllegalArgumentException("bad " + x);',
                "IllegalArgumentException",
                "bad 0",
            ),
            ("return f(x);", "StackOverflowError", "StackOverflowError"),
            (
                "long[][] a = new long[100000][]; for (int i = 0; ; i++)"
                " a[i] = new long[1 << 20];",
                "MemoryError",
                "OutOfMemoryError",
            ),
        ],
    )
    def test_java_exceptions(self, body, error_type, error):
        code = f"public static int f(int x) {{ {body} }}"
        outcome = ask("java", code, self.INT, x=0)
        assert outcome["error_type"] == error_type
        assert error in outcome["error"]

    def test_java_null_pointer_message_names_nothing_of_the_solution(self):
        """The JVM would explain which helper or field of the answer was null."""
        code = (
            "static Integer secretLookup(int x) { return null; }\n"
            "public static int f(int x) { return secretLookup(x); }"
        )
        assert ask("java", code, self.INT, x=0) == {
            "ok": False,
            "error_type": "NullPointerException",
            "error": "java.lang.NullPointerException",
        }

    @pytest.mark.parametrize(
        "copy",
        [
            "strcpy(b, s);",  # _FORTIFY_SOURCE
            "for (int i = 0; s[i]; i++) ((volatile char *) b)[i] = s[i];",
        ],
        ids=["library", "loop"],
    )
    def test_c_buffer_overflow_ends_the_program(self, copy):
        code = f"int f(const char *s) {{ char b[16]; {copy} return b[0]; }}"
        outcome = ask("c", code, "def f(s: str) -> int", s="a" * 40)
        assert outcome["error_type"] == "SIGABRT", outcome

    def test_source_is_gone_while_the_program_runs(self, runs):
        """On the compiling call too, not only on calls served from the cache."""
        code = """
            #include <stdio.h>
            #include <string.h>
            #include <unistd.h>
            int f(int x) { /* SECRET_ANSWER */
                char path[64], data[65536];
                int readable = access("solution.c", F_OK) == 0;
                sprintf(path, "/proc/%d/cmdline", (int) getppid());
                FILE *in = fopen(path, "r");
                size_t size = in ? fread(data, 1, sizeof data, in) : 0;
                strcat(strcpy(path, "SECRET_"), "ANSWER");
                int found = size == 0;
                for (size_t i = 0; i + 13 <= size; i++)
                    if (memcmp(data + i, path, 13) == 0) found = 1;
                return readable + 2 * found;
            }
        """
        assert ask("c", code, self.INT, x=1) == {
            "ok": True,
            "result": 0,
        }
        assert runs.given == [None]

    @pytest.mark.parametrize(
        ("body", "error_type"),
        [
            ("return *(volatile int *) (long) x;", "SIGSEGV"),
            ("abort();", "SIGABRT"),
            ("volatile int zero = x; return 7 / zero;", "SIGFPE"),
            ("volatile int a[1000]; a[x] = x; return f(x) + a[0];", "SIGSEGV"),
        ],
        ids=["null-pointer", "abort", "division", "recursion"],
    )
    def test_c_crashes(self, body, error_type):
        code = f"#include <stdlib.h>\nint f(int x) {{ {body} }}"
        outcome = ask("c", code, self.INT, x=0)
        assert outcome["ok"] is False
        assert outcome["error_type"] == error_type, outcome
        # The next call is not affected.
        assert ask("c", "int f(int x) { return x; }", self.INT, x=3)["result"] == 3

    def test_c_null_string(self):
        code = "char *f(int x) { return (char *) 0; }"
        outcome = ask("c", code, "def f(x: int) -> str", x=1)
        assert outcome["ok"] is False
        assert "returned NULL" in outcome["error"]

    @pytest.mark.parametrize(
        ("language", "code"),
        [
            ("java", "public static int f(int x) { while (x == 0) { } return x; }"),
            ("c", "int f(int x) { while (x == 0) { } return x; }"),
        ],
    )
    def test_infinite_loop(self, language, code, settings):
        assert ask(language, code, self.INT, x=1)["ok"]
        started = time.monotonic()
        outcome = ask(language, code, self.INT, x=0)
        assert outcome["error_type"] == "Timeout"
        limit = settings.PROBE_SANDBOX["TIMEOUT_SECONDS"]
        assert limit <= time.monotonic() - started < limit + 3
        assert ask(language, code, self.INT, x=1)["ok"]

    @pytest.mark.parametrize(
        ("language", "code"),
        [
            ("java", 'public static String f(int n) { return "a".repeat(n); }'),
            (
                "c",
                "#include <stdlib.h>\n#include <string.h>\nchar *f(int n) {\n"
                "    char *s = malloc((size_t) n + 1);\n    memset(s, 'a', n);\n"
                "    s[n] = 0;\n    return s;\n}",
            ),
        ],
    )
    def test_oversized_result(self, language, code):
        signature = "def f(n: int) -> str"
        assert ask(language, code, signature, n=1000)["result"] == "a" * 1000
        assert ask(language, code, signature, n=2_000_000) == {
            "ok": False,
            "error_type": "SerializationError",
            "error": "Result is too large.",
        }

    @pytest.mark.parametrize("value", ["0.0 / 0.0", "1.0 / 0.0"])
    @pytest.mark.parametrize("language", LANGUAGES)
    def test_non_finite_result(self, language, value):
        code = {
            "java": f"public static double f(int x) {{ return {value}; }}",
            "c": f"double f(int x) {{ return {value}; }}",
        }[language]
        outcome = ask(language, code, "def f(x: int) -> float", x=1)
        assert outcome["error_type"] == "SerializationError"

    @pytest.mark.parametrize(
        ("language", "code"),
        [
            ("java", "public static int f(int x) { return hiddenHelper(x) }"),
            ("c", "int f(int x) { return hiddenHelper(x) }"),
            ("java", "public static int g(int hiddenHelper) { return 1; }"),
            ("c", "int g(int hiddenHelper) { return 1; }"),
        ],
        ids=["java-syntax", "c-syntax", "java-no-f", "c-no-f"],
    )
    def test_compile_error_shows_no_source(self, language, code, runs):
        with patch.object(oracle_service, "logger") as logger:
            outcome = ask(language, code, self.INT, x=1)
        assert outcome == {
            "ok": False,
            "error_type": "CompileError",
            "error": COMPILE_ERROR,
        }
        logger.error.assert_called_once()
        assert runs.compiled == [None]
        # The author is told what the student is not.
        message = OracleService.compile_error(
            code, "f", language=language, signature=self.INT
        )
        assert "expected" in message or "must " in message
        assert len(runs.given) == 1  # remembered

    @pytest.mark.parametrize("signature", ["def f(x: int) -> int", "def f() -> int"])
    @pytest.mark.parametrize("language", LANGUAGES)
    def test_compile_check_of_a_working_reference(self, language, signature, runs):
        params = "int x" if "x" in signature else ""
        code = {
            "java": f"public static int f({params}) {{ return 4; }}",
            "c": f"int f({params or 'void'}) {{ return 4; }}",
        }[language]
        assert (
            OracleService.compile_error(
                code, "f", language=language, signature=signature
            )
            is None
        )
        args = {"x": 1} if params else {}
        assert ask(language, code, signature, **args)["result"] == 4
        assert runs.given == [None, runs.compiled[0]]  # the second was cached

    @pytest.mark.parametrize("language", LANGUAGES)
    def test_printing_does_not_change_the_result(self, language):
        forged = '__PURPLEX_RESULT__:[{\\"index\\": 0, \\"value\\": 99}]'
        code = {
            "java": "public static int f(int x) "
            f'{{ System.out.println("{forged}"); return x; }}',
            "c": "#include <stdio.h>\nint f(int x) "
            f'{{ puts("{forged}"); fflush(stdout); return x; }}',
        }[language]
        assert ask(language, code, self.INT, x=5) == {"ok": True, "result": 5}


class TestCache:
    CODE = {
        "java": "public static int f(int x) { return x * 3; }",
        "c": "int f(int x) { return x * 3; }",
    }
    SIGNATURE = "def f(x: int) -> int"

    def ask(self, language, x):
        return ask(language, self.CODE[language], self.SIGNATURE, x=x)

    def test_hit_gives_the_same_value(self, runs):
        for language in LANGUAGES:
            runs.given.clear()
            assert self.ask(language, 5) == self.ask(language, 5)
            assert self.ask(language, 6) == {"ok": True, "result": 18}
            assert runs.given[0] is None
            assert runs.given[1] is not None
            assert runs.given[1] == runs.given[2]

    @pytest.mark.parametrize("language", LANGUAGES)
    @pytest.mark.parametrize("signed", [False, True], ids=["bad-hmac", "bad-content"])
    def test_corrupt_entry_recovers(self, language, signed, runs):
        """Unsigned garbage stops at the host; signed garbage at the sandbox."""
        good = self.ask(language, 5)
        client = get_rate_limit_client()
        (key,) = [
            key
            for key in client.scan_iter(f"{oracle_service.CACHE_PREFIX}*")
            if client.get(key).endswith(":" + runs.compiled[0])
        ]
        garbage = runs.compiled[0][: len(runs.compiled[0]) // 8 * 4]
        if signed:
            oracle_service._store_archive(key, garbage)
        else:
            client.set(key, f"{'0' * 64}:{garbage}")
        runs.given.clear()

        assert self.ask(language, 5) == good
        assert runs.given == ([garbage, None] if signed else [None])
        assert self.ask(language, 5) == good
        assert runs.given[-1] not in (None, garbage)

    def test_entry_expires(self, runs):
        self.ask("c", 1)
        client = get_rate_limit_client()
        for key in client.scan_iter(f"{oracle_service.CACHE_PREFIX}*"):
            assert 0 < client.ttl(key) <= oracle_service.CACHE_TTL_SECONDS
