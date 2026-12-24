"""Java: problems whose solution is one or more bare static methods.

The student writes only the method(s). The runner wraps them in
``class Solution`` (in ``Solution.java``) and generates ``Main.java``, which
calls the method once per test and prints the framed result line that
``services/test_grading.py`` grades on the host. It also prints each test's
record as soon as the test finishes, so a timeout or crash later in the run
does not lose the tests that already finished. Test inputs are written into
``Main.java`` as typed literals (``literals.py``); expected outputs never are.

An oracle call (``build_oracle_job``) has its own ``Main.java``: it makes one
call (``RunMode.CALL``) and reads the arguments at run time
(``oracle_wire.py``), so it holds no input and depends on the signature only.

Students and the LLM often write more than bare methods. The policy, applied
the same way to student code, reference solutions and generated code:

- Comments and Javadoc anywhere, including before the first method: kept
  (they are legal inside the class body).
- ``import`` declarations before the first method: moved to line 1 of
  ``Solution.java``, in front of the class header; their own lines are left
  blank.
- One class around all of the code (``public class Solution { ... }``, under
  any name): the class header and its closing brace are blanked out, so the
  methods become members of ``Solution``.
- A method without ``static``: not changed. It fails to compile, and the
  compiler message says the method must be static.

Blanking keeps every newline, so compiler line numbers in ``Solution.java``
are still the line numbers the student typed.
"""

import math
import re
from itertools import pairwise
from typing import Any

from .base import (
    ORACLE_RESULT_TOO_LARGE,
    Language,
    RunMode,
    SandboxJob,
    SignatureForm,
    ValueType,
    register_language,
)
from .literals import (
    JAVA_HARNESS_TYPE_NAMES,
    JAVA_LITERALS,
    JAVA_TYPE_NAMES,
    LiteralError,
    check_value,
    display_string,
    render_literal,
)
from .oracle_wire import encode_arguments
from .signature import parse_function_signature, parse_return_type, value_type

_COMMENT_PREFIX = "//"

STUDENT_FILE = "Solution.java"
HARNESS_FILE = "Main.java"

# Put in front of the student's first line, on the same line, so compiler
# line numbers in Solution.java are the student's own. The student's own
# imports go between the two parts.
_DEFAULT_IMPORTS = "import java.util.*; "
_CLASS_HEADER = "class Solution {"
SOLUTION_PREFIX = _DEFAULT_IMPORTS + _CLASS_HEADER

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
# Without the JVM's explanation of a NullPointerException: students see the
# message, and it names the reference solution's helpers, fields and variables.
ORACLE_RUN_ARGV: tuple[str, ...] = (
    "java",
    "-XX:-ShowCodeDetailsInExceptionMessages",
    *RUN_ARGV[1:],
)

# The sandbox result protocol, as defined in docker_execution_service (this
# pure module cannot import it; a unit test keeps the copies equal).
RESULT_MARKER = "__PURPLEX_TEST_RESULTS__:"
RECORD_MARKER = "__PURPLEX_TEST_RECORD__:"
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

# The code shape the runner accepts (see the module docstring), as guidelines
# for LLM prompts that generate Java.
PROMPT_RULES: tuple[str, ...] = (
    "Write each implementation as a bare static method: no class around it "
    "and no main method",
    "Do not write package or import declarations; java.util.* is already imported",
    "Helper methods are allowed; make them static and put them in the same "
    "code block as the method that uses them",
)

_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DEF_NAME_RE = re.compile(r"\s*def\s+(\w+)\s*\(")

# A method header: optional annotations (@Override, @SuppressWarnings("x")),
# modifiers with exactly one "static", optional type parameters, the return
# type, then the name and "(". Each annotation starts with "@" and "static"
# is not in _MODIFIERS, so a run of either can be matched only one way (no
# backtracking blow-up on long or malicious input).
_ANNOTATIONS = r"(?:@[A-Za-z_$][\w$.]*(?![\w$.])\s*(?:\([^()]*\)\s*)?)*"
_MODIFIERS = r"(?:(?:public|protected|private|final|synchronized|strictfp)\s+)*"
_RETURN_TYPE = r"[A-Za-z_$][\w$.]*(?:\s*<[^;{}()]*>)?(?:\s*\[\s*\])*"
_STATIC_METHOD = (
    rf"{_ANNOTATIONS}{_MODIFIERS}static\s+{_MODIFIERS}"
    rf"(?:<[^;{{}}()]*>\s*)?{_RETURN_TYPE}\s+"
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
# javac's message for an instance method called from the harness.
_NON_STATIC_RE = re.compile(r"^error: non-static method ")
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


def _param_text(pname: str, kind: ValueType) -> str:
    return f"{JAVA_TYPE_NAMES[kind]} {pname}"


def _header_text(returns: str, name: str, params: str) -> str:
    return f"public static {returns} {name}({params})"


def _render_signature(canonical_sig: str) -> str:
    name, params, returns = _parse(canonical_sig)
    rendered = ", ".join(_param_text(pname, kind) for pname, kind in params)
    return _header_text(JAVA_TYPE_NAMES[returns], name, rendered)


def _defines_function(code: str, name: str) -> bool:
    # Each "name(" is checked against the text before it, back to the last
    # character that cannot be inside a header. Linear in the code size.
    # Comments and literals are blanked first, so they cannot match.
    code = _mask(code)
    for match in re.finditer(rf"(?<![\w$]){re.escape(name)}\s*\(", code):
        start = match.start()
        window_start = max(0, start - _HEADER_WINDOW)
        boundary = max(code.rfind(char, window_start, start) for char in ";{}()=")
        window = code[max(boundary + 1, window_start) : start]
        if _HEADER_PREFIX_RE.fullmatch(window):
            return True
    return False


def _extract_function_name(code: str) -> str | None:
    # The first method, after comments, imports and a wrapping class header.
    layout = _Layout(code)
    match = _FUNCTION_NAME_RE.match(layout.masked, layout.body_start)
    return match.group(1) if match else None


def _function_stub(name: str, comment: str) -> str:
    return f"public static ... {name}(...) {{\n    {_COMMENT_PREFIX} {comment}\n}}"


def _split_functions(text: str) -> list[str]:
    # Each piece runs from a method header to the brace that closes its body,
    # so prose after a method (LLM output without code fences) is dropped.
    bounds = [match.start() for match in _METHOD_START_RE.finditer(text)]
    bounds.append(len(text))
    pieces = []
    for start, end in pairwise(bounds):
        piece = text[start:end]
        masked = _mask(piece)
        open_index = masked.find("{")
        close = _matching_brace(masked, open_index) if open_index != -1 else None
        if close is not None:
            piece = piece[: close + 1]
        pieces.append(piece.strip())
    return pieces


def _stub_text(header: str, comment: str) -> str:
    return f"{header} {{\n    {_COMMENT_PREFIX} {comment}\n}}"


def _signature_stub(signature: str, comment: str) -> str:
    return _stub_text(_render_signature(signature), comment)


def _format_value(value: Any) -> str:
    """A test value as Java writes it: true, "text", {1, 2}, Double.NaN."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isnan(value):
            return "Double.NaN"
        if math.isinf(value):
            return (
                "Double.POSITIVE_INFINITY" if value > 0 else "Double.NEGATIVE_INFINITY"
            )
        return repr(value)
    if isinstance(value, str):
        return display_string(value)
    if isinstance(value, (list, tuple)):
        return "{" + ", ".join(_format_value(item) for item in value) + "}"
    return repr(value)


def _syntax_precheck(code: str) -> str | None:
    # No host-side check: javac in the sandbox is the syntax check.
    return None


# --- Student code layout ---------------------------------------------------------

_WHITESPACE_RE = re.compile(r"\s*")
_IMPORT_RE = re.compile(
    r"import\s+(?:static\s+)?[A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*"
    r"(?:\s*\.\s*\*)?\s*;"
)
_WRAPPER_RE = re.compile(
    r"(?:(?:public|protected|private|final|abstract|strictfp)\s+)*"
    r"class\s+[A-Za-z_$][\w$]*\s*\{"
)


def _mask(code: str) -> str:
    """``code`` with comments and the insides of literals turned into spaces.

    Same length and the same newlines, so positions and line numbers carry
    over. String, character and text-block literals keep their delimiters.
    An unterminated comment or literal is masked to the end. Linear time.
    Unicode escapes are not translated (javac translates them first, so code
    that hides a quote or a comment behind one is masked differently than
    javac reads it; that can only make it fail to compile).
    """
    out = list(code)
    length = len(code)

    def blank(start: int, end: int) -> None:
        for k in range(start, end):
            if out[k] != "\n":
                out[k] = " "

    def literal_end(start: int, closer: str, multiline: bool) -> int:
        # Index of the closing delimiter, or the end of the line or code.
        k = start
        while k < length:
            if code[k] == "\\":
                k += 2
            elif code.startswith(closer, k):
                return k
            elif code[k] == "\n" and not multiline:
                return k
            else:
                k += 1
        return length

    i = 0
    while i < length:
        if code.startswith("//", i):
            end = code.find("\n", i)
            end = length if end == -1 else end
            blank(i, end)
            i = end
        elif code.startswith("/*", i):
            end = code.find("*/", i + 2)
            end = length if end == -1 else end + 2
            blank(i, end)
            i = end
        elif code.startswith('"""', i):
            end = literal_end(i + 3, '"""', multiline=True)
            blank(i + 3, end)
            i = end + 3
        elif code[i] in "\"'":
            end = literal_end(i + 1, code[i], multiline=False)
            blank(i + 1, end)
            i = end + 1
        else:
            i += 1
    return "".join(out)


def _matching_brace(masked: str, open_index: int) -> int | None:
    """Index of the ``}`` that closes the ``{`` at ``open_index``, if any."""
    depth = 0
    for k in range(open_index, len(masked)):
        char = masked[k]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return k
    return None


class _Layout:
    """Where the parts of submitted Java code are (see the module docstring).

    Attributes:
        masked: The code with comments and literal contents blanked.
        imports: Leading import declarations, each normalized to one line.
        blanked: ``(start, end)`` spans to blank out: the imports, and a
            wrapping class's header and closing brace.
        body_start: Index where the methods start.
    """

    def __init__(self, code: str):
        masked = _mask(code)
        position = 0
        imports: list[str] = []
        blanked: list[tuple[int, int]] = []
        while True:
            position = _WHITESPACE_RE.match(masked, position).end()
            match = _IMPORT_RE.match(masked, position)
            if match is None:
                break
            imports.append(" ".join(match.group(0).split()))
            blanked.append(match.span())
            position = match.end()
        match = _WRAPPER_RE.match(masked, position)
        if match is not None:
            close = _matching_brace(masked, match.end() - 1)
            if close is not None and not masked[close + 1 :].strip():
                blanked.append(match.span())
                blanked.append((close, close + 1))
                position = match.end()
        self.masked = masked
        self.imports = imports
        self.blanked = blanked
        self.body_start = position


def _solution_source(code: str) -> str:
    """Solution.java for the submitted code (see the module docstring)."""
    layout = _Layout(code)
    chars = list(code)
    for start, end in layout.blanked:
        for k in range(start, end):
            if chars[k] != "\n":
                chars[k] = " "
    imports = "".join(f"{line} " for line in layout.imports)
    body = "".join(chars)
    # The closing brace goes on its own line: a trailing line comment in the
    # code cannot swallow it.
    return f"{_DEFAULT_IMPORTS}{imports}{_CLASS_HEADER}{body}\n}}\n"


# --- Harness ------------------------------------------------------------------

# Main.java, before the per-test methods. Names are fully qualified, so a
# class the student declares with the same simple name (String, Object, ...)
# does not replace them. That is not a security boundary: student code can
# close class Solution and declare a top-level class named "java", which
# obscures the package java (JLS 6.4.2) and changes what java.lang.String
# means here. Grading does not depend on this file being intact: the host
# grades whatever values the run reports against expected outputs that never
# enter the container, so a subverted harness can only report wrong values
# (tests/sandbox/test_java_sandbox.py, TestRedTeam). No comment or string in
# it contains a backslash followed by "u": Java would read that as a unicode
# escape before anything else.
_HARNESS_HEAD = r"""public final class Main {
    // Captured before any student class is initialized, so System.setOut in
    // student code cannot redirect the result line.
    private static final java.io.FileOutputStream OUT =
        new java.io.FileOutputStream(java.io.FileDescriptor.out);
    private static final java.lang.String MARKER = "__MARKER__";
    private static final java.lang.String RECORD_MARKER = "__RECORD_MARKER__";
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

    // Writes one test's record as soon as the test finishes (called with
    // LOCK held), so the tests that finished keep their results when a
    // later test runs out of time and the result line is never written.
    private static void report(java.lang.String record) {
        java.lang.String line = "\n" + RECORD_MARKER + record + "\n";
        try {
            OUT.write(line.getBytes(java.nio.charset.StandardCharsets.US_ASCII));
            OUT.flush();
        } catch (java.io.IOException e) {
            // The result line may still carry the record.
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
            report(RECORDS[index]);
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
                report(record);
            }
        }
    }

"""

# The rest of a Main.java: values as JSON text (constants MAX_RESULT and HEX).
_JSON_METHODS = r"""    // JSON string in ASCII: quote, backslash, control characters and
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

"""

_MAIN_METHOD = r"""    public static void main(java.lang.String[] args) {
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
        (_HARNESS_HEAD + _JSON_METHODS + _MAIN_METHOD)
        .replace("__MARKER__", RESULT_MARKER)
        .replace("__RECORD_MARKER__", RECORD_MARKER)
        .replace("__MAX_RESULT__", str(MAX_RESULT_BYTES))
        .replace("__MAX_ERROR__", str(MAX_ERROR_CHARS))
        .replace("__COUNT__", str(len(all_inputs)))
        .replace("__CALLS__", "\n".join(calls))
    )
    return head + "".join(methods) + "}\n"


def _checked_harness(
    function_name: str,
    params: list[tuple[str, ValueType]],
    returns: ValueType,
    all_inputs: list[list],
) -> str:
    """``_harness``, also rejecting a harness too large to pass to the sandbox.

    Raises:
        LiteralError: A test input does not fit the signature, or the inputs
            are too large.
    """
    harness = _harness(function_name, params, returns, all_inputs)
    if len(harness) > MAX_HARNESS_CHARS:
        raise LiteralError(
            f"The test inputs are too large to run ({len(harness)} characters "
            f"of generated Java; the limit is {MAX_HARNESS_CHARS})"
        )
    return harness


# --- Oracle calls -----------------------------------------------------------------

# Main.java for one call. Fully qualified names, and no backslash followed by
# "u", for the reasons given at _HARNESS_HEAD. The record goes to file
# descriptor 3, which the driver opens for this process.
_ORACLE_HEAD = r"""public final class Main {
    private static final int MAX_RESULT = __MAX_RESULT__;
    private static final int MAX_ERROR = __MAX_ERROR__;
    private static final char[] HEX = "0123456789abcdef".toCharArray();
    private static byte[] input;
    private static int next = 0;

    private Main() {
    }

    private static void send(java.lang.String record) {
        try (java.io.FileOutputStream out =
                new java.io.FileOutputStream("/proc/self/fd/3")) {
            out.write(record.getBytes(java.nio.charset.StandardCharsets.US_ASCII));
        } catch (java.io.IOException e) {
            // Nothing else can carry the record.
        }
    }

    private static java.lang.String errorRecord(java.lang.String type, java.lang.String text) {
        java.lang.StringBuilder out = new java.lang.StringBuilder("{\"error\":");
        quote(out, text.length() > MAX_ERROR ? text.substring(0, MAX_ERROR) : text);
        out.append(",\"error_type\":");
        quote(out, type);
        return out.append('}').toString();
    }

    private static java.lang.String thrownRecord(java.lang.Throwable thrown) {
        java.lang.String name = thrown.getClass().getName();
        java.lang.String text = null;
        try {
            text = thrown.toString();
        } catch (java.lang.Throwable ignored) {
            // An exception whose toString throws.
        }
        int start = java.lang.Math.max(name.lastIndexOf('.'), name.lastIndexOf('$')) + 1;
        return errorRecord(name.substring(start), text == null ? name : text);
    }

    private static java.lang.String valueRecord(java.lang.String json) {
        if (json == null || json.length() > MAX_RESULT) {
            return errorRecord("SerializationError", "__TOO_LARGE__");
        }
        return "{\"value\":" + json + "}";
    }

    // The next line of the input, without its newline.
    private static java.lang.String token() {
        int end = next;
        while (input[end] != '\n') {
            end++;
        }
        java.lang.String text = new java.lang.String(
            input, next, end - next, java.nio.charset.StandardCharsets.US_ASCII);
        next = end + 1;
        return text;
    }

    private static int readInt() {
        return java.lang.Integer.parseInt(token());
    }

    private static double readDouble() {
        return java.lang.Double.longBitsToDouble(
            java.lang.Long.parseUnsignedLong(token(), 16));
    }

    private static boolean readBoolean() {
        return token().equals("1");
    }

    private static java.lang.String readString() {
        java.lang.String hex = token();
        byte[] bytes = new byte[hex.length() / 2];
        for (int i = 0; i < bytes.length; i++) {
            bytes[i] = (byte) java.lang.Integer.parseInt(hex.substring(2 * i, 2 * i + 2), 16);
        }
        return new java.lang.String(bytes, java.nio.charset.StandardCharsets.UTF_8);
    }

    private static int[] readInts() {
        int[] items = new int[readInt()];
        for (int i = 0; i < items.length; i++) {
            items[i] = readInt();
        }
        return items;
    }

    private static double[] readDoubles() {
        double[] items = new double[readInt()];
        for (int i = 0; i < items.length; i++) {
            items[i] = readDouble();
        }
        return items;
    }

    private static boolean[] readBooleans() {
        boolean[] items = new boolean[readInt()];
        for (int i = 0; i < items.length; i++) {
            items[i] = readBoolean();
        }
        return items;
    }

    private static java.lang.String[] readStrings() {
        java.lang.String[] items = new java.lang.String[readInt()];
        for (int i = 0; i < items.length; i++) {
            items[i] = readString();
        }
        return items;
    }

"""

# halt skips shutdown hooks and threads the called code left running.
_ORACLE_MAIN = r"""    private static java.lang.String call() {
__READS__
        try {
            __TYPE__ result = Solution.__NAME__(__ARGS__);
            return valueRecord(json(result));
        } catch (java.lang.Throwable thrown) {
            return thrownRecord(thrown);
        }
    }

    public static void main(java.lang.String[] args) {
        java.lang.String record;
        try {
            input = java.lang.System.in.readAllBytes();
            record = call();
        } catch (java.lang.OutOfMemoryError full) {
            // Thrown again while the record of the first one was written.
            record = errorRecord("OutOfMemoryError", "java.lang.OutOfMemoryError");
        } catch (java.lang.Throwable broken) {
            record = errorRecord("SandboxError", "The arguments could not be read");
        }
        send(record);
        java.lang.Runtime.getRuntime().halt(0);
    }
}
"""

_READERS: dict[ValueType, str] = {
    ValueType.INT: "readInt()",
    ValueType.FLOAT: "readDouble()",
    ValueType.BOOL: "readBoolean()",
    ValueType.STR: "readString()",
    ValueType.LIST_OF_INT: "readInts()",
    ValueType.LIST_OF_FLOAT: "readDoubles()",
    ValueType.LIST_OF_BOOL: "readBooleans()",
    ValueType.LIST_OF_STR: "readStrings()",
}


def _oracle_harness(
    function_name: str, params: list[tuple[str, ValueType]], returns: ValueType
) -> str:
    """Main.java for one call whose arguments are read at run time."""
    reads = "\n".join(
        f"        {JAVA_HARNESS_TYPE_NAMES[kind]} arg{position} = {_READERS[kind]};"
        for position, (_, kind) in enumerate(params)
    )
    return (
        (_ORACLE_HEAD + _JSON_METHODS + _ORACLE_MAIN)
        .replace("__MAX_RESULT__", str(MAX_RESULT_BYTES))
        .replace("__MAX_ERROR__", str(MAX_ERROR_CHARS))
        .replace("__TOO_LARGE__", ORACLE_RESULT_TOO_LARGE)
        .replace("__READS__", reads)
        .replace("__TYPE__", JAVA_HARNESS_TYPE_NAMES[returns])
        .replace("__NAME__", function_name)
        .replace("__ARGS__", ", ".join(f"arg{i}" for i in range(len(params))))
    )


def _build_oracle_job(code: str, function_name: str, signature: str) -> SandboxJob:
    """The Java job for one oracle call (``Language.build_oracle_job``).

    Raises:
        ValueError: The function name or signature is not usable in Java.
    """
    if not _is_identifier(function_name):
        raise ValueError(f"{function_name!r} cannot be used as a Java method name")
    _, params, returns = _parse(signature)
    return SandboxJob(
        student_file=STUDENT_FILE,
        student_source=_solution_source(code),
        harness_file=HARNESS_FILE,
        harness_source=_oracle_harness(function_name, params, returns),
        compile_argv=COMPILE_ARGV,
        run_argv=ORACLE_RUN_ARGV,
        mode=RunMode.CALL,
    )


def _encode_oracle_args(signature: str, args: dict[str, Any]) -> str:
    _, params, _ = _parse(signature)
    return encode_arguments(params, args)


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
    harness = _checked_harness(function_name, params, returns, all_inputs)
    return SandboxJob(
        student_file=STUDENT_FILE,
        student_source=_solution_source(code),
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
    headers = [f"Your function must have the signature {expected}"]
    if any(
        in_harness and _NON_STATIC_RE.match(block[0]) for in_harness, block in blocks
    ):
        headers.append("The method must be static: add the static keyword to it")
    return "\n".join(headers + kept)


def _check_problem(
    signature: str,
    function_name: str,
    reference_solution: str,
    test_cases: list[dict],
) -> list[tuple[str, str]]:
    """Authoring-time check of a Java problem (``Language.check_problem``).

    The signature and test inputs go through the same parsing and literal
    rendering as ``_build_sandbox_job`` (32-bit ints, class-file limits,
    harness size), so a problem that passes here can be run. Expected outputs
    must have the declared return type.
    """
    try:
        signature_name, params, returns = _parse(signature)
    except ValueError as error:
        return [("function_signature", str(error))]
    errors: list[tuple[str, str]] = []
    name = function_name or signature_name
    if not _is_identifier(name):
        errors.append(
            (
                "function_name",
                f"{name!r} cannot be used as a Java method name (it is not an "
                "identifier, or it is a Java keyword)",
            )
        )
        return errors
    if name != signature_name:
        errors.append(
            (
                "function_name",
                f"The function name {name!r} does not match the name in the "
                f"signature ({signature_name!r})",
            )
        )
    if reference_solution and not _defines_function(reference_solution, name):
        errors.append(
            (
                "reference_solution",
                "The reference solution must define the method "
                f"{_render_signature(signature)}",
            )
        )
    try:
        _checked_harness(
            name, params, returns, [test.get("inputs") for test in test_cases]
        )
    except LiteralError as error:
        errors.append(("test_cases", str(error)))
    for index, test in enumerate(test_cases):
        try:
            check_value(returns, test.get("expected_output"))
        except LiteralError as error:
            errors.append(("test_cases", f"Test {index + 1}, expected output: {error}"))
    return errors


def _harness_diagnostic(line: str) -> bool:
    match = _DIAGNOSTIC_RE.match(line)
    return match is not None and match.group("file") == HARNESS_FILE


_SIGNATURE_FORM = SignatureForm(
    header=_header_text("{returns}", "{name}", "{params}"),
    params={kind: _param_text("{name}", kind) for kind in JAVA_TYPE_NAMES},
    returns=JAVA_TYPE_NAMES,
    type_labels=JAVA_TYPE_NAMES,
    stub=_stub_text("{signature}", "{comment}"),
    reserved_words=JAVA_RESERVED,
)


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
        format_value=_format_value,
        signature_stub=_signature_stub,
        prompt_rules=PROMPT_RULES,
        build_sandbox_job=_build_sandbox_job,
        explain_compile_error=_explain_compile_error,
        check_problem=_check_problem,
        build_oracle_job=_build_oracle_job,
        encode_oracle_args=_encode_oracle_args,
        signature_form=_SIGNATURE_FORM,
    )
)
