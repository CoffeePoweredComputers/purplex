"""Java: problems whose solution is one or more bare static methods.

The student writes only the method(s). The runner wraps them in
``class Solution`` (in ``Solution.java``) and generates ``Main.java``, which
calls the method once per test and prints the framed result line that
``services/test_grading.py`` grades on the host. Test inputs are written into
``Main.java`` as typed literals (``literals.py``); expected outputs never are.
"""

import re
from itertools import pairwise

from .base import Language, RunMode, SandboxJob, ValueType, register_language
from .literals import (
    JAVA_HARNESS_TYPE_NAMES,
    JAVA_LITERALS,
    JAVA_TYPE_NAMES,
    LiteralError,
    render_literal,
)
from .signature import parse_function_signature, parse_return_type, value_type

_COMMENT_PREFIX = "//"

STUDENT_FILE = "Solution.java"
HARNESS_FILE = "Main.java"

# Put in front of the student's first line, on the same line, so compiler
# line numbers in Solution.java are the student's own.
SOLUTION_PREFIX = "import java.util.*; class Solution {"

# JVM options for both javac and the test run. They must equal
# JAVAC_JVM_FLAGS in docker/sandbox/Dockerfile (there with a -J prefix): the
# AppCDS archive for javac is only used when they match.
JVM_FLAGS: tuple[str, ...] = (
    "-Xmx96m",
    "-XX:+UseSerialGC",
    "-XX:TieredStopAtLevel=1",
    "-XX:CICompilerCount=1",
    "-Xshare:auto",
    "-XX:-UsePerfData",
    "-XX:ReservedCodeCacheSize=16m",
)
CDS_ARCHIVE = "/opt/purplex/cds/javac.jsa"

COMPILE_ARGV: tuple[str, ...] = (
    "javac",
    *(f"-J{flag}" for flag in JVM_FLAGS),
    f"-J-XX:SharedArchiveFile={CDS_ARCHIVE}",
    "-proc:none",
    "-g:none",
    "-encoding",
    "UTF-8",
    "-d",
    ".",
    STUDENT_FILE,
    HARNESS_FILE,
)
RUN_ARGV: tuple[str, ...] = ("java", *JVM_FLAGS, "-cp", ".", "Main")

# The sandbox result protocol, as defined in docker_execution_service (this
# pure module cannot import it; a unit test keeps the copies equal).
RESULT_MARKER = "__PURPLEX_TEST_RESULTS__:"
MAX_RESULT_BYTES = 1024 * 1024
MAX_ERROR_CHARS = 1000

# The harness travels to the container as one argv string, and Linux caps a
# single argument at 128 KiB.
MAX_HARNESS_CHARS = 120 * 1024

# Java's class-file limits, which the generated Main.java must stay within;
# javac rejects it otherwise ("code too large", "constant string too long").
# A string constant holds at most 65535 bytes of modified UTF-8, and javac
# also rejects a constant string of 65535 or more characters.
MAX_STRING_BYTES = 65534
# A method holds at most 65535 bytes of bytecode, and each test's arguments
# are built inside its one test method. An array element costs at most 8
# bytes (dup, sipush index, ldc_w value, store), so 7500 elements leave room
# for the rest of the method. Under MAX_HARNESS_CHARS the constant pool
# (65535 entries per class) cannot fill up: a distinct constant takes at
# least five characters of source and at most two entries.
MAX_ARRAY_ELEMENTS_PER_TEST = 7500

# Java keywords, the literals true/false/null and the restricted identifiers
# that cannot name a method or parameter (or cannot be called unqualified).
JAVA_RESERVED = frozenset(
    """
    abstract assert boolean break byte case catch char class const continue
    default do double else enum extends final finally float for goto if
    implements import instanceof int interface long native new package private
    protected public return short static strictfp super switch synchronized
    this throw throws transient try void volatile while _ true false null
    var yield record sealed permits
    """.split()
)

_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DEF_NAME_RE = re.compile(r"\s*def\s+(\w+)\s*\(")

# A method header: modifiers with exactly one "static", optional type
# parameters, the return type, then the name and "(". "static" is not in
# _MODIFIERS, so a run of modifiers can be matched only one way (no
# backtracking blow-up on long or malicious input).
_MODIFIERS = r"(?:(?:public|protected|private|final|synchronized|strictfp)\s+)*"
_RETURN_TYPE = r"[A-Za-z_$][\w$.]*(?:\s*<[^;{}()]*>)?(?:\s*\[\s*\])*"
_STATIC_METHOD = (
    rf"{_MODIFIERS}static\s+{_MODIFIERS}(?:<[^;{{}}()]*>\s*)?{_RETURN_TYPE}\s+"
)
# Everything of a header that comes before the method name.
_HEADER_PREFIX_RE = re.compile(rf"\s*{_STATIC_METHOD}")
# How far before a method name its header may start.
_HEADER_WINDOW = 300
_FUNCTION_NAME_RE = re.compile(rf"\s*{_STATIC_METHOD}([A-Za-z_$][\w$]*)\s*\(")
_METHOD_START_RE = re.compile(rf"^[ \t]*{_STATIC_METHOD}[A-Za-z_$][\w$]*\s*\(", re.M)

# javac diagnostics: "Main.java:12: error: message".
_DIAGNOSTIC_RE = re.compile(r"^(?P<file>[\w$.-]+\.java):\d+: (?P<text>.*)$")
# What may follow a diagnostic: javac's indented details ("  required: int"),
# and the closing count ("2 errors") or a "Note:" line.
_DETAIL_RE = re.compile(r"^  \S")
_SUMMARY_RE = re.compile(r"^(?:\d+ (?:error|warning)s?|Note: .*)$")
# javac's messages for a class-file limit: in Main.java they mean the test
# inputs are too large, not that the student's signature is wrong.
_CLASS_FILE_LIMIT_RE = re.compile(
    r"^error: (?:code too large|constant string too long|too many constants"
    r"|UTF8 representation for string)"
)


def _is_identifier(name: str) -> bool:
    return _IDENTIFIER_RE.fullmatch(name) is not None and name not in JAVA_RESERVED


def _java_type(type_hint: str, what: str) -> ValueType:
    kind = value_type(type_hint)
    if kind not in JAVA_TYPE_NAMES:
        raise ValueError(
            f"{what} has type {type_hint!r}, which Java problems do not support "
            "(use int, float, bool, str or a list of one of them)"
        )
    return kind


def _parse(signature: str) -> tuple[str, list[tuple[str, ValueType]], ValueType]:
    """Name, typed parameters and return type of a canonical ``def`` string.

    Raises:
        ValueError: The signature has no name or return type, a name is not a
            Java identifier, or a type is not one Java problems support.
    """
    match = _DEF_NAME_RE.match(signature)
    if match is None:
        raise ValueError(f"Not a function signature: {signature!r}")
    name = match.group(1)
    if not _is_identifier(name):
        raise ValueError(f"{name!r} cannot be used as a Java method name")
    params = []
    for param in parse_function_signature(signature):
        if not _is_identifier(param["name"]):
            raise ValueError(
                f"{param['name']!r} cannot be used as a Java parameter name"
            )
        what = f"Parameter {param['name']}"
        params.append((param["name"], _java_type(param["type"], what)))
    return_hint = parse_return_type(signature)
    if return_hint is None:
        raise ValueError("Java problems need a return type in the signature")
    return name, params, _java_type(return_hint, "The return value")


def _render_signature(canonical_sig: str) -> str:
    name, params, returns = _parse(canonical_sig)
    rendered = ", ".join(f"{JAVA_TYPE_NAMES[kind]} {pname}" for pname, kind in params)
    return f"public static {JAVA_TYPE_NAMES[returns]} {name}({rendered})"


def _defines_function(code: str, name: str) -> bool:
    # Each "name(" is checked against the text before it, back to the last
    # character that cannot be inside a header. Linear in the code size.
    for match in re.finditer(rf"(?<![\w$]){re.escape(name)}\s*\(", code):
        start = match.start()
        window_start = max(0, start - _HEADER_WINDOW)
        boundary = max(code.rfind(char, window_start, start) for char in ";{}()=")
        window = code[max(boundary + 1, window_start) : start]
        if _HEADER_PREFIX_RE.fullmatch(window):
            return True
    return False


def _extract_function_name(code: str) -> str | None:
    match = _FUNCTION_NAME_RE.match(code)
    return match.group(1) if match else None


def _function_stub(name: str, comment: str) -> str:
    return f"public static ... {name}(...) {{\n    {_COMMENT_PREFIX} {comment}\n}}"


def _split_functions(text: str) -> list[str]:
    bounds = [match.start() for match in _METHOD_START_RE.finditer(text)]
    bounds.append(len(text))
    return [text[start:end].strip() for start, end in pairwise(bounds)]


def _syntax_precheck(code: str) -> str | None:
    # No host-side check: javac in the sandbox is the syntax check.
    return None


# --- Harness ------------------------------------------------------------------

# Main.java, before the per-test methods. Every name is fully qualified so a
# top-level class in the student's file cannot shadow it. No comment or
# string in it contains a backslash followed by "u": Java would read that as
# a unicode escape before anything else.
_HARNESS_HEAD = r"""public final class Main {
    // Captured before any student class is initialized, so System.setOut in
    // student code cannot redirect the result line.
    private static final java.io.FileOutputStream OUT =
        new java.io.FileOutputStream(java.io.FileDescriptor.out);
    private static final java.lang.String MARKER = "__MARKER__";
    private static final int MAX_RESULT = __MAX_RESULT__;
    private static final int MAX_ERROR = __MAX_ERROR__;
    private static final int COUNT = __COUNT__;
    private static final java.lang.String TOO_LARGE = "Result is too large to grade";
    private static final char[] HEX = "0123456789abcdef".toCharArray();
    private static final java.lang.Object LOCK = new java.lang.Object();
    private static final java.lang.String[] RECORDS = new java.lang.String[COUNT];
    private static final boolean[] IS_VALUE = new boolean[COUNT];
    private static boolean emitted = false;

    private Main() {
    }

    // Writes the result line once: at the end of main, or from the shutdown
    // hook when student code calls System.exit first.
    private static void emit() {
        java.lang.StringBuilder line = new java.lang.StringBuilder();
        synchronized (LOCK) {
            if (emitted) {
                return;
            }
            emitted = true;
            join(line, false);
            if (line.length() > MAX_RESULT) {
                line.setLength(0);
                join(line, true);
            }
        }
        line.insert(0, MARKER).insert(0, '\n').append('\n');
        try {
            OUT.write(line.toString().getBytes(java.nio.charset.StandardCharsets.US_ASCII));
            OUT.flush();
        } catch (java.io.IOException e) {
            // Nothing else can carry the results.
        }
    }

    private static void join(java.lang.StringBuilder line, boolean valuesTooLarge) {
        line.append('[');
        boolean first = true;
        for (int i = 0; i < COUNT; i++) {
            if (RECORDS[i] == null) {
                continue;
            }
            if (!first) {
                line.append(',');
            }
            first = false;
            line.append(valuesTooLarge && IS_VALUE[i] ? errorRecord(i, TOO_LARGE) : RECORDS[i]);
        }
        line.append(']');
    }

    private static java.lang.String errorRecord(int index, java.lang.String message) {
        java.lang.StringBuilder out = new java.lang.StringBuilder();
        out.append("{\"index\":").append(index).append(",\"error\":");
        quote(out, message);
        return out.append('}').toString();
    }

    private static void value(int index, java.lang.String json) {
        synchronized (LOCK) {
            if (emitted) {
                return;
            }
            if (json == null || json.length() > MAX_RESULT) {
                RECORDS[index] = errorRecord(index, TOO_LARGE);
                IS_VALUE[index] = false;
            } else {
                RECORDS[index] = "{\"index\":" + index + ",\"value\":" + json + "}";
                IS_VALUE[index] = true;
            }
        }
    }

    private static void error(int index, java.lang.Throwable thrown) {
        java.lang.String text = null;
        try {
            text = thrown.toString();
        } catch (java.lang.Throwable ignored) {
            // A student exception whose toString throws.
        }
        if (text == null) {
            text = thrown.getClass().getName();
        }
        if (text.length() > MAX_ERROR) {
            text = text.substring(0, MAX_ERROR);
        }
        java.lang.String record = errorRecord(index, text);
        synchronized (LOCK) {
            if (!emitted) {
                RECORDS[index] = record;
                IS_VALUE[index] = false;
            }
        }
    }

    // JSON string in ASCII: quote, backslash, control characters and
    // everything from 0x7f up are written as four-digit hex escapes.
    private static void quote(java.lang.StringBuilder out, java.lang.String text) {
        out.append('"');
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (c >= 0x20 && c < 0x7f && c != '"' && c != '\\') {
                out.append(c);
            } else {
                out.append('\\').append('u')
                    .append(HEX[(c >> 12) & 15]).append(HEX[(c >> 8) & 15])
                    .append(HEX[(c >> 4) & 15]).append(HEX[c & 15]);
            }
        }
        out.append('"');
    }

    private static java.lang.String json(int v) {
        return java.lang.Integer.toString(v);
    }

    // NaN and the infinities as the Python runner writes them.
    private static java.lang.String json(double v) {
        if (java.lang.Double.isNaN(v)) {
            return "NaN";
        }
        if (v == java.lang.Double.POSITIVE_INFINITY) {
            return "Infinity";
        }
        if (v == java.lang.Double.NEGATIVE_INFINITY) {
            return "-Infinity";
        }
        return java.lang.Double.toString(v);
    }

    private static java.lang.String json(boolean v) {
        return v ? "true" : "false";
    }

    // null when the value is too large to report.
    private static java.lang.String json(java.lang.String v) {
        if (v == null) {
            return "null";
        }
        if (v.length() > MAX_RESULT) {
            return null;
        }
        java.lang.StringBuilder out = new java.lang.StringBuilder();
        quote(out, v);
        return out.toString();
    }

    private static java.lang.String json(int[] v) {
        if (v == null) {
            return "null";
        }
        java.lang.StringBuilder out = new java.lang.StringBuilder("[");
        for (int i = 0; i < v.length; i++) {
            if (out.length() > MAX_RESULT) {
                return null;
            }
            out.append(i == 0 ? "" : ",").append(json(v[i]));
        }
        return out.append(']').toString();
    }

    private static java.lang.String json(double[] v) {
        if (v == null) {
            return "null";
        }
        java.lang.StringBuilder out = new java.lang.StringBuilder("[");
        for (int i = 0; i < v.length; i++) {
            if (out.length() > MAX_RESULT) {
                return null;
            }
            out.append(i == 0 ? "" : ",").append(json(v[i]));
        }
        return out.append(']').toString();
    }

    private static java.lang.String json(boolean[] v) {
        if (v == null) {
            return "null";
        }
        java.lang.StringBuilder out = new java.lang.StringBuilder("[");
        for (int i = 0; i < v.length; i++) {
            if (out.length() > MAX_RESULT) {
                return null;
            }
            out.append(i == 0 ? "" : ",").append(json(v[i]));
        }
        return out.append(']').toString();
    }

    private static java.lang.String json(java.lang.String[] v) {
        if (v == null) {
            return "null";
        }
        java.lang.StringBuilder out = new java.lang.StringBuilder("[");
        for (int i = 0; i < v.length; i++) {
            java.lang.String item = json(v[i]);
            if (item == null || out.length() > MAX_RESULT) {
                return null;
            }
            out.append(i == 0 ? "" : ",").append(item);
        }
        return out.append(']').toString();
    }

    public static void main(java.lang.String[] args) {
        java.lang.Runtime.getRuntime().addShutdownHook(new java.lang.Thread(Main::emit));
__CALLS__
        emit();
        // Skips shutdown hooks and threads the student code left running.
        java.lang.Runtime.getRuntime().halt(0);
    }
"""

# One method per test keeps each method far below Java's 64 KiB code limit.
_TEST_METHOD = """
    static void test__INDEX__() {
        try {
            __TYPE__ result = Solution.__NAME__(__ARGS__);
            value(__INDEX__, json(result));
        } catch (java.lang.Throwable thrown) {
            error(__INDEX__, thrown);
        }
    }
"""

# A test's own catch can fail too (out of memory); the next test still runs.
_TEST_CALL = "        try { test__INDEX__(); } catch (java.lang.Throwable ignored) { }"


def _modified_utf8_length(text: str) -> int:
    """Bytes of ``text`` in a class file's constant pool (modified UTF-8).

    As in UTF-8, except that NUL takes two bytes and a character above
    U+FFFF is a surrogate pair of three bytes each.
    """
    utf8 = len(text.encode("utf-8", "surrogatepass"))
    above_bmp = len(text.encode("utf-16-le", "surrogatepass")) // 2 - len(text)
    return utf8 + text.count("\0") + 2 * above_bmp


def _check_class_file_limits(
    test: str, params: list[tuple[str, ValueType]], args: list
) -> None:
    """Reject inputs that would make Main.java exceed Java's class-file limits.

    Raises:
        LiteralError: A string is too long for a constant, or the test's
            arrays have too many elements for one method.
    """
    elements = 0
    for (pname, kind), arg in zip(params, args, strict=True):
        if kind is ValueType.STR:
            strings = [arg]
        elif kind is ValueType.LIST_OF_STR:
            strings = arg
        else:
            strings = []
        for text in strings:
            size = _modified_utf8_length(text)
            if size > MAX_STRING_BYTES:
                raise LiteralError(
                    f"{test}, parameter {pname}: a string of {size} bytes is too "
                    f"large for Java (the limit is {MAX_STRING_BYTES} bytes)"
                )
        if type(arg) is list:
            elements += len(arg)
    if elements > MAX_ARRAY_ELEMENTS_PER_TEST:
        raise LiteralError(
            f"{test} has {elements} array elements, too many for Java (the "
            f"limit is {MAX_ARRAY_ELEMENTS_PER_TEST} per test)"
        )


def _harness(
    function_name: str,
    params: list[tuple[str, ValueType]],
    returns: ValueType,
    all_inputs: list[list],
) -> str:
    """Generate Main.java for the given test inputs.

    Raises:
        LiteralError: A test input does not fit the signature.
    """
    methods = []
    calls = []
    for index, args in enumerate(all_inputs):
        test = f"Test {index + 1}"
        if type(args) is not list or len(args) != len(params):
            count = len(args) if type(args) is list else "no"
            raise LiteralError(
                f"{test} has {count} input(s), but {function_name} takes {len(params)}"
            )
        rendered = []
        for (pname, kind), arg in zip(params, args, strict=True):
            try:
                rendered.append(render_literal(JAVA_LITERALS, kind, arg))
            except LiteralError as error:
                raise LiteralError(f"{test}, parameter {pname}: {error}") from None
        _check_class_file_limits(test, params, args)
        index_text = str(index)
        methods.append(
            _TEST_METHOD.replace("__INDEX__", index_text)
            .replace("__TYPE__", JAVA_HARNESS_TYPE_NAMES[returns])
            .replace("__NAME__", function_name)
            .replace("__ARGS__", ", ".join(rendered))
        )
        calls.append(_TEST_CALL.replace("__INDEX__", index_text))
    head = (
        _HARNESS_HEAD.replace("__MARKER__", RESULT_MARKER)
        .replace("__MAX_RESULT__", str(MAX_RESULT_BYTES))
        .replace("__MAX_ERROR__", str(MAX_ERROR_CHARS))
        .replace("__COUNT__", str(len(all_inputs)))
        .replace("__CALLS__", "\n".join(calls))
    )
    return head + "".join(methods) + "}\n"


def _build_sandbox_job(
    code: str, function_name: str, signature: str, all_inputs: list[list]
) -> SandboxJob:
    """The Java sandbox job for one run.

    Raises:
        ValueError: The signature is not usable in Java, or a test input does
            not fit it (``LiteralError``), or the inputs are too large.
    """
    if not _is_identifier(function_name):
        raise ValueError(f"{function_name!r} cannot be used as a Java method name")
    _, params, returns = _parse(signature)
    harness = _harness(function_name, params, returns, all_inputs)
    if len(harness) > MAX_HARNESS_CHARS:
        raise LiteralError(
            f"The test inputs are too large to run ({len(harness)} characters "
            f"of generated Java; the limit is {MAX_HARNESS_CHARS})"
        )
    return SandboxJob(
        student_file=STUDENT_FILE,
        student_source=f"{SOLUTION_PREFIX}{code}\n}}\n",
        harness_file=HARNESS_FILE,
        harness_source=harness,
        compile_argv=COMPILE_ARGV,
        run_argv=RUN_ARGV,
        mode=RunMode.SINGLE,
    )


def _explain_compile_error(message: str, signature: str) -> str:
    """Make javac errors in the generated harness readable.

    An error in Main.java means the student's method does not fit the
    signature the harness calls. Such errors get a prefix naming the expected
    signature, and keep only javac's message and its indented detail lines
    (``required:``, ``found:``, ...): the file name and line number mean
    nothing to the student, and the source excerpt shows the test's inputs,
    hidden tests included. Errors in Solution.java are the student's own and
    are kept as they are. A class-file limit hit in Main.java ("code too
    large") is the test inputs' fault, not the student's, and says so.
    """
    lines = message.splitlines()
    if not any(_harness_diagnostic(line) for line in lines):
        return message
    # Blocks: a diagnostic header with what follows it, and whether it is
    # in the harness. A harness error repeats once per test; it is shown once.
    blocks: list[tuple[bool, list[str]]] = [(False, [])]
    for line in lines:
        match = _DIAGNOSTIC_RE.match(line)
        if match is not None:
            in_harness = match.group("file") == HARNESS_FILE
            blocks.append((in_harness, [match.group("text") if in_harness else line]))
        elif _SUMMARY_RE.match(line):
            blocks.append((False, [line]))
        elif not blocks[-1][0] or _DETAIL_RE.match(line):
            blocks[-1][1].append(line)
    if any(
        in_harness and _CLASS_FILE_LIMIT_RE.match(block[0])
        for in_harness, block in blocks
    ):
        # Nothing else is kept: javac may quote a hidden test's input here.
        return (
            "The test inputs are too large for Java; the problem's tests must "
            "be changed (this is not an error in your code)"
        )
    kept: list[str] = []
    seen: set[tuple[str, ...]] = set()
    for in_harness, block in blocks:
        if in_harness:
            if tuple(block) in seen:
                continue
            seen.add(tuple(block))
        kept.extend(block)
    try:
        expected = _render_signature(signature)
    except ValueError:
        expected = signature
    return f"Your function must have the signature {expected}\n" + "\n".join(kept)


def _harness_diagnostic(line: str) -> bool:
    match = _DIAGNOSTIC_RE.match(line)
    return match is not None and match.group("file") == HARNESS_FILE


JAVA = register_language(
    Language(
        key="java",
        label="Java",
        fence="java",
        comment_prefix=_COMMENT_PREFIX,
        ace_mode="java",
        runner_key="java",
        is_identifier=_is_identifier,
        render_signature=_render_signature,
        defines_function=_defines_function,
        extract_function_name=_extract_function_name,
        function_stub=_function_stub,
        split_functions=_split_functions,
        syntax_precheck=_syntax_precheck,
        build_sandbox_job=_build_sandbox_job,
        explain_compile_error=_explain_compile_error,
    )
)
