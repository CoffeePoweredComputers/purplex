"""C: problems whose solution is one C function (plus helpers).

The student writes the function, and any helper functions it calls, in
``solution.c``. The runner generates ``main.c``, in two parts:

- Declarations: the standard headers code may rely on (``PRELUDE_HEADERS``)
  and the function, declared with the problem's signature. gcc puts this
  part in front of ``solution.c`` (``-include main.c``), so code that defines
  the function differently does not compile, and messages about the
  student's code name ``solution.c`` and the line the student typed.
- The harness: test inputs, calls and reporting, compiled as its own
  translation unit. The student's macros, statics and syntax errors cannot
  reach it, and the compiler never prints its source (no excerpts), so
  compile errors cannot show a hidden test's input.

Calling conventions (``render_signature`` writes them out):

- ``int``, ``float``, ``bool``, ``str`` parameters are ``int``, ``double``,
  ``bool`` and ``const char*``.
- A list parameter ``xs`` is two parameters: ``const T* xs, int xs_len``
  (``const char** xs`` for a list of strings).
- A ``str`` return is a ``char*`` the function allocates with ``malloc``.
- A list return is a ``T*`` the function allocates with ``malloc``, and the
  function takes a last parameter ``int* out_len`` where it stores the length.
  A list of strings cannot be returned.
- ``main`` must not be defined: the harness has it.

The harness checks a returned pointer before reading it: NULL is an error
(except for an empty array), and so is a pointer into the stack (a local
variable of the returned function), even when its bytes happen to be intact.

Each test runs in its own process (``RunMode.PER_TEST``): the driver starts the
program with the test index as its last argument, and the harness writes that
test's record to file descriptor 3. A crash, ``abort`` or ``exit`` costs only
that test. A hang uses up the run's time limit, which all tests share, so the
tests after it are reported as not run. Test inputs are written into ``main.c`` as typed
literals (``literals.py``); expected outputs never are, and the host grades
(``services/test_grading.py``), so nothing the program does can claim more than
the values it returned.

An oracle call (``build_oracle_job``) uses the same ``main.c`` layout, but
its harness makes one call (``RunMode.CALL``) and reads the arguments at run
time (``oracle_wire.py``), so ``main.c`` holds no input and depends on the
signature only.
"""

import math
import re
from typing import Any

from .base import (
    ORACLE_RESULT_TOO_LARGE,
    PORTABLE_VALUE_TYPES,
    Language,
    RunMode,
    SandboxJob,
    SignatureForm,
    ValueType,
    register_language,
)
from .literals import (
    C_ELEMENT_TYPE_NAMES,
    C_LITERALS,
    LiteralError,
    check_value,
    display_string,
    render_literal,
)
from .oracle_wire import encode_arguments
from .signature import parse_function_signature, parse_return_type, value_type

_COMMENT_PREFIX = "//"

STUDENT_FILE = "solution.c"
HARNESS_FILE = "main.c"
PROGRAM_FILE = "prog"

# Warnings that mean the code cannot work, promoted to errors: a call to an
# undeclared function (a missing #include or a misspelt name), a missing
# return value, returning the address of a local variable, and pointer/int
# mix-ups.
_ERROR_WARNINGS: tuple[str, ...] = (
    "-Werror=implicit-function-declaration",
    "-Werror=implicit-int",
    "-Werror=return-type",
    "-Werror=return-local-addr",
    "-Werror=incompatible-pointer-types",
    "-Werror=int-conversion",
)

# Two translation units: solution.c with main.c's declarations in front of
# it (-include), and main.c, whose second inclusion of itself is the harness.
# No source excerpts in diagnostics: an excerpt of main.c would show test
# inputs, hidden tests included.
COMPILE_ARGV: tuple[str, ...] = (
    "gcc",
    "-std=c11",
    "-O1",
    "-pipe",
    "-fno-diagnostics-show-caret",
    "-fdiagnostics-color=never",
    "-fmax-errors=20",
    *_ERROR_WARNINGS,
    "-include",
    HARNESS_FILE,
    "-o",
    PROGRAM_FILE,
    STUDENT_FILE,
    HARNESS_FILE,
    "-lm",
)
RUN_ARGV: tuple[str, ...] = (f"./{PROGRAM_FILE}",)

# An oracle runs an instructor's code on input a student chose, so a buffer
# overflow in it must end the program, not hand it to the student.
ORACLE_COMPILE_ARGV: tuple[str, ...] = (
    COMPILE_ARGV[0],
    "-fstack-protector-strong",
    "-D_FORTIFY_SOURCE=2",
    *COMPILE_ARGV[1:],
)

# Address space of each test process. The container's memory limit is
# shared by every process in it; this keeps one test's allocations from
# reaching it.
ADDRESS_SPACE_LIMIT = 128 * 1024 * 1024

# The sandbox result protocol, as defined in docker_execution_service (this
# pure module cannot import it; a unit test keeps the copies equal).
MAX_RESULT_BYTES = 1024 * 1024

# The harness travels to the container as one argv string, and Linux caps a
# single argument at 128 KiB.
MAX_HARNESS_CHARS = 120 * 1024

# Most elements a returned array may have: each takes at least two bytes of
# JSON ("0,"), so a longer one cannot be reported anyway.
MAX_RETURNED_ELEMENTS = MAX_RESULT_BYTES // 2

# Name of the length parameter a list-returning function gets.
OUT_LEN = "out_len"
_OUT_LEN_PARAM = f"int* {OUT_LEN}"
# What C writes between the parentheses of a function without parameters.
_NO_PARAMS = "void"

# C keywords (C11), the <stdbool.h> and <stddef.h> macros a name would
# collide with, and main, which the harness defines.
C_RESERVED = frozenset(
    """
    auto break case char const continue default do double else enum extern
    float for goto if inline int long register restrict return short signed
    sizeof static struct switch typedef union unsigned void volatile while
    _Alignas _Alignof _Atomic _Bool _Complex _Generic _Imaginary _Noreturn
    _Static_assert _Thread_local bool true false NULL main
    """.split()
)

# Headers included in front of the student's code, as the prompt tells the
# LLM. Code may include them again, or include other standard headers.
PRELUDE_HEADERS: tuple[str, ...] = (
    "ctype.h",
    "float.h",
    "limits.h",
    "math.h",
    "stdbool.h",
    "stddef.h",
    "stdint.h",
    "stdio.h",
    "stdlib.h",
    "string.h",
)

# The code shape the runner accepts (see the module docstring), as guidelines
# for LLM prompts that generate C.
PROMPT_RULES: tuple[str, ...] = (
    "Write each implementation as C11 functions only: no main function",
    "The headers "
    + ", ".join(f"<{header}>" for header in PRELUDE_HEADERS)
    + " are already included; #include any other standard header you use",
    "Helper functions are allowed; define them before the function that uses "
    "them, in the same code block",
    "An array parameter is followed by its length; a returned string or array "
    "must be allocated with malloc, and a returned array's length is stored "
    "in *out_len",
    'Never return NULL for an empty result: return an empty string ("" in '
    "memory from malloc), or an array with *out_len set to 0",
)

_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DEF_NAME_RE = re.compile(r"\s*def\s+(\w+)\s*\(")
# A name followed by "(", as in a definition (checked further by _definitions).
_NAME_CALL_RE = re.compile(r"(?<!\w)([A-Za-z_]\w*)\s*\(")

# Return type of the function, by value type. Scalars come back by value;
# strings and arrays as a malloc'd pointer.
_RETURN_TYPE_NAMES: dict[ValueType, str] = {
    ValueType.INT: "int",
    ValueType.FLOAT: "double",
    ValueType.BOOL: "bool",
    ValueType.STR: "char*",
    ValueType.LIST_OF_INT: "int*",
    ValueType.LIST_OF_FLOAT: "double*",
    ValueType.LIST_OF_BOOL: "bool*",
}

_LIST_ELEMENT: dict[ValueType, ValueType] = {
    ValueType.LIST_OF_INT: ValueType.INT,
    ValueType.LIST_OF_FLOAT: ValueType.FLOAT,
    ValueType.LIST_OF_BOOL: ValueType.BOOL,
    ValueType.LIST_OF_STR: ValueType.STR,
}

# gcc diagnostics: "solution.c:12:5: error: message" (no excerpts, see
# above). The force-included main.c is named "./main.c".
_DIAGNOSTIC_RE = re.compile(
    r"^(?:\./)?(?P<file>[\w.-]+\.c):\d+:\d+: "
    r"(?P<kind>error|warning|note): (?P<text>.*)$"
)
# Lines that only say where an included file came from, which function a
# message is in, or that warnings became errors: "In file included from
# <command-line>:", "solution.c: In function 'f':", "cc1: some warnings being
# treated as errors".
_CONTEXT_RE = re.compile(
    r"^(?:In file included from .*|\s+from .*|[\w.-]+\.c: In .*|<command-line>.*"
    r"|cc1: some warnings being treated as errors)$"
)
# The linker: "/usr/bin/ld: ...", "main.c:(.text+0x5): undefined reference
# to `f'" and "collect2: error: ld returned 1 exit status".
_LINKER_RE = re.compile(r"^(?:/\S*ld: .*|\S+:\(\.\w+.*|collect2: .*)$")
_UNDEFINED_RE = re.compile(r"undefined reference to `(?P<name>\w+)'")
_MAIN_DEFINED_RE = re.compile(r"multiple definition of `main'")


def _is_identifier(name: str) -> bool:
    return _IDENTIFIER_RE.fullmatch(name) is not None and name not in C_RESERVED


def _c_type(type_hint: str, what: str) -> ValueType:
    kind = value_type(type_hint)
    if kind not in _LIST_ELEMENT and kind not in C_ELEMENT_TYPE_NAMES:
        raise ValueError(
            f"{what} has type {type_hint!r}, which C problems do not support "
            "(use int, float, bool, str or a list of one of them)"
        )
    return kind


def _parse(signature: str) -> tuple[str, list[tuple[str, ValueType]], ValueType]:
    """Name, typed parameters and return type of a canonical ``def`` string.

    Raises:
        ValueError: The signature has no name or return type, a name is not
            usable in C, a type is not one C problems support, the return
            type is a list of strings, or a generated length parameter
            (``xs_len``, ``out_len``) would collide with a parameter.
    """
    match = _DEF_NAME_RE.match(signature)
    if match is None:
        raise ValueError(f"Not a function signature: {signature!r}")
    name = match.group(1)
    if not _is_identifier(name):
        raise ValueError(f"{name!r} cannot be used as a C function name")
    params = []
    for param in parse_function_signature(signature):
        if not _is_identifier(param["name"]):
            raise ValueError(f"{param['name']!r} cannot be used as a C parameter name")
        what = f"Parameter {param['name']}"
        params.append((param["name"], _c_type(param["type"], what)))
    return_hint = parse_return_type(signature)
    if return_hint is None:
        raise ValueError("C problems need a return type in the signature")
    returns = _c_type(return_hint, "The return value")
    if returns is ValueType.LIST_OF_STR:
        raise ValueError(
            "C problems cannot return a list of strings (list[str]); return a "
            "single str or a list of int, float or bool instead"
        )
    names = [pname for pname, _ in params]
    generated = [f"{pname}_len" for pname, kind in params if kind in _LIST_ELEMENT]
    if returns in _LIST_ELEMENT:
        generated.append(OUT_LEN)
    for extra in generated:
        if extra in names:
            raise ValueError(
                f"Parameter {extra} collides with the length parameter C adds "
                f"for an array; rename it"
            )
    return name, params, returns


def _param_text(pname: str, kind: ValueType) -> str:
    element = _LIST_ELEMENT.get(kind)
    if element is None:
        return f"{C_ELEMENT_TYPE_NAMES[kind]} {pname}"
    if element is ValueType.STR:
        return f"const char** {pname}, int {pname}_len"
    return f"const {C_ELEMENT_TYPE_NAMES[element]}* {pname}, int {pname}_len"


def _header_text(returns: str, name: str, params: str) -> str:
    return f"{returns} {name}({params})"


def _declaration(
    name: str, params: list[tuple[str, ValueType]], returns: ValueType
) -> str:
    parts = [_param_text(pname, kind) for pname, kind in params]
    if returns in _LIST_ELEMENT:
        parts.append(_OUT_LEN_PARAM)
    return _header_text(
        _RETURN_TYPE_NAMES[returns], name, ", ".join(parts) or _NO_PARAMS
    )


def _render_signature(canonical_sig: str) -> str:
    return _declaration(*_parse(canonical_sig))


def _stub_text(header: str, comment: str) -> str:
    return f"{header} {{\n    {_COMMENT_PREFIX} {comment}\n}}"


def _signature_stub(signature: str, comment: str) -> str:
    return _stub_text(_render_signature(signature), comment)


def _function_stub(name: str, comment: str) -> str:
    return f"... {name}(...) {{\n    {_COMMENT_PREFIX} {comment}\n}}"


def _format_value(value: Any) -> str:
    """A test value as C writes it: true, "text", {1, 2}, NAN, NULL."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isnan(value):
            return "NAN"
        if math.isinf(value):
            return "INFINITY" if value > 0 else "-INFINITY"
        return repr(value)
    if isinstance(value, str):
        return display_string(value)
    if isinstance(value, (list, tuple)):
        return "{" + ", ".join(_format_value(item) for item in value) + "}"
    return repr(value)


def _syntax_precheck(code: str) -> str | None:
    # No host-side check: gcc in the sandbox is the syntax check.
    return None


# --- Reading C source -------------------------------------------------------------

# How far before a function's name its header may start.
_HEADER_WINDOW = 300
_HEADER_CHARS_RE = re.compile(r"[\s\w*]+")
_BODY_START_RE = re.compile(r"\s*\{")


def _mask(code: str) -> str:
    """``code`` with comments, literal contents and preprocessor lines blanked.

    Same length and the same newlines, so positions carry over. String and
    character literals keep their quotes. A preprocessor directive is
    blanked with its backslash-continued lines. An unterminated comment or
    literal is masked to the end of the code or line. Linear time.
    """
    out = list(code)
    length = len(code)

    def blank(start: int, end: int) -> None:
        for k in range(start, end):
            if out[k] != "\n":
                out[k] = " "

    i = 0
    at_line_start = True
    while i < length:
        char = code[i]
        if char == "\n":
            at_line_start = True
            i += 1
        elif char in " \t\r\f\v":
            i += 1
        elif at_line_start and char == "#":
            end = i
            while end < length and code[end] != "\n":
                end += 2 if code[end] == "\\" else 1
            end = min(end, length)
            blank(i, end)
            i = end
        else:
            at_line_start = False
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
            elif char in "\"'":
                end = i + 1
                while end < length and code[end] not in (char, "\n"):
                    end += 2 if code[end] == "\\" else 1
                end = min(end, length)
                blank(i + 1, end)
                i = end + 1 if end < length and code[end] == char else end
            else:
                i += 1
    return "".join(out)


def _pairs(masked: str) -> tuple[dict[int, int], dict[int, int]]:
    """Matching brackets, and the brace depth at each "(", in one pass.

    Returns:
        ``(closer_of, brace_depth)``: the index of the ")" or "}" that closes
        the "(" or "{" at an index, and the number of unclosed "{" before
        each "(". A closer that does not match the innermost opener is
        ignored.
    """
    closer_of: dict[int, int] = {}
    brace_depth: dict[int, int] = {}
    stack: list[int] = []
    braces = 0
    for k, char in enumerate(masked):
        if char == "(":
            brace_depth[k] = braces
            stack.append(k)
        elif char == "{":
            braces += 1
            stack.append(k)
        elif char in ")}":
            opener = "(" if char == ")" else "{"
            if stack and masked[stack[-1]] == opener:
                closer_of[stack.pop()] = k
                if char == "}":
                    braces -= 1
    return closer_of, brace_depth


def _is_header(window: str) -> bool:
    # Type names, qualifiers and stars, with at least one word.
    return _HEADER_CHARS_RE.fullmatch(window) is not None and any(
        char.isalnum() or char == "_" for char in window
    )


def _definitions(code: str) -> list[tuple[str, int, int]]:
    """Top-level function definitions in ``code``, in source order.

    A definition is a name at brace depth 0, followed by a parameter list
    and a body, with only type names, qualifiers and stars before it: back
    to the previous ";", "{" or "}", or, when that stretch holds anything
    else (prose around unfenced LLM output), on the name's own line.
    Linear in the size of the code.

    Returns:
        ``(name, header start, index of the closing brace)`` per definition.
    """
    masked = _mask(code)
    closer_of, brace_depth = _pairs(masked)
    found = []
    resume = 0
    for match in _NAME_CALL_RE.finditer(masked):
        start = match.start()
        open_paren = match.end() - 1
        if start < resume or brace_depth.get(open_paren) != 0:
            continue
        close_paren = closer_of.get(open_paren)
        if close_paren is None:
            continue
        body = _BODY_START_RE.match(masked, close_paren + 1)
        if body is None:
            continue
        close_brace = closer_of.get(body.end() - 1)
        if close_brace is None:
            continue
        window_start = max(0, start - _HEADER_WINDOW)
        boundary = max(masked.rfind(c, window_start, start) for c in ";{}") + 1
        line_start = max(boundary, masked.rfind("\n", window_start, start) + 1)
        for header_start in (max(boundary, window_start), line_start):
            window = masked[header_start:start]
            if _is_header(window):
                header_start += len(window) - len(window.lstrip())
                found.append((match.group(1), header_start, close_brace))
                resume = close_brace + 1
                break
    return found


def _defines_function(code: str, name: str) -> bool:
    return any(found == name for found, _, _ in _definitions(code))


def _extract_function_name(code: str) -> str | None:
    # The last definition: in C, helpers come before the function that
    # calls them.
    definitions = _definitions(code)
    return definitions[-1][0] if definitions else None


def _split_functions(text: str) -> list[str]:
    # Each piece runs from a function's header to its closing brace, so prose
    # around the functions (LLM output without code fences) is dropped.
    return [text[start : end + 1].strip() for _, start, end in _definitions(text)]


# --- Harness ------------------------------------------------------------------

# Guard macro of main.c's declarations part.
_GUARD = "PURPLEX_DECLARATIONS"

# The harness part of main.c. Everything here is static, out of the student's
# way (the student's code is another translation unit). It is not a security
# boundary: student code runs in this process and can do anything this code
# can. Grading does not depend on it: the host grades the reported values
# against expected outputs that never enter the container.
_HARNESS_SUPPORT = r"""
#include <stdint.h>
#include <unistd.h>

#define PURPLEX_MAX_RESULT __MAX_RESULT__
#define PURPLEX_MAX_ELEMENTS __MAX_ELEMENTS__
#define PURPLEX_RECORD_FD 3
#define PURPLEX_UNSET INT_MIN
/* How far below main's frame the stack may reach (above the 8 MiB stack
   limit, below the gap of at least 128 MiB that Linux leaves between the
   stack and mapped memory). */
#define PURPLEX_STACK_SPAN ((uintptr_t) 64 << 20)

/* An address in main's frame; set by main. The tested function's frame,
   and so its local variables, lie below it. */
static uintptr_t purplex_stack_top = 0;

/* The JSON of the returned value. Static, so reporting needs no memory the
   student's code may have used up. */
static char purplex_out[PURPLEX_MAX_RESULT];
static size_t purplex_len = 0;
static bool purplex_full = false;

static void purplex_put(const char *text, size_t size) {
    if (purplex_full || size > PURPLEX_MAX_RESULT - purplex_len) {
        purplex_full = true;
        return;
    }
    memcpy(purplex_out + purplex_len, text, size);
    purplex_len += size;
}

static void purplex_puts(const char *text) {
    purplex_put(text, strlen(text));
}

static void purplex_send(const char *data, size_t size) {
    while (size > 0) {
        ssize_t written = write(PURPLEX_RECORD_FD, data, size);
        if (written <= 0) {
            return;
        }
        data += written;
        size -= (size_t) written;
    }
}

/* Reports an error for this test and ends the process. The messages are
   constants without quotes or backslashes, so they need no escaping. */
static void purplex_fail(const char *message) {
    purplex_send("{\"error\":\"", 10);
    purplex_send(message, strlen(message));
    purplex_send("\"}", 2);
    _exit(0);
}

/* Reports the value in purplex_out. */
static void purplex_report(void) {
    if (purplex_full) {
        purplex_fail("Result is too large to grade");
    }
    purplex_send("{\"value\":", 9);
    purplex_send(purplex_out, purplex_len);
    purplex_send("}", 1);
}

static void purplex_put_int(int value) {
    char text[16];
    int size = snprintf(text, sizeof text, "%d", value);
    purplex_put(text, (size_t) size);
}

/* NaN and the infinities as the other runners write them; a finite value
   always with a "." or an exponent, so it reads back as a float. */
static void purplex_put_double(double value) {
    char text[40];
    if (isnan(value)) {
        purplex_puts("NaN");
        return;
    }
    if (isinf(value)) {
        purplex_puts(value > 0 ? "Infinity" : "-Infinity");
        return;
    }
    int size = snprintf(text, sizeof text, "%.17g", value);
    purplex_put(text, (size_t) size);
    if (strpbrk(text, ".e") == NULL) {
        purplex_puts(".0");
    }
}

static void purplex_put_bool(bool value) {
    purplex_puts(value ? "true" : "false");
}

static void purplex_put_escape(unsigned long unit) {
    static const char hex[] = "0123456789abcdef";
    char text[6] = {'\\', 'u', hex[(unit >> 12) & 15], hex[(unit >> 8) & 15],
                    hex[(unit >> 4) & 15], hex[unit & 15]};
    purplex_put(text, 6);
}

/* A JSON string in ASCII. Returns false when the text is not valid UTF-8
   (overlong forms, surrogates and code points above U+10FFFF included).
   Stops early once the result is too large, so an unterminated string is
   read no further than that. */
static bool purplex_put_string(const char *text) {
    const unsigned char *p = (const unsigned char *) text;
    purplex_put("\"", 1);
    while (*p != 0 && !purplex_full) {
        unsigned long point;
        int extra;
        unsigned char first = *p;
        if (first < 0x80) {
            point = first;
            extra = 0;
        } else if (first >= 0xC2 && first <= 0xDF) {
            point = first & 0x1F;
            extra = 1;
        } else if (first >= 0xE0 && first <= 0xEF) {
            point = first & 0x0F;
            extra = 2;
        } else if (first >= 0xF0 && first <= 0xF4) {
            point = first & 0x07;
            extra = 3;
        } else {
            return false;
        }
        for (int i = 1; i <= extra; i++) {
            if ((p[i] & 0xC0) != 0x80) {
                return false;
            }
            point = (point << 6) | (p[i] & 0x3F);
        }
        if ((extra == 2 && point < 0x800) || (extra == 3 && point < 0x10000)
                || point > 0x10FFFF || (point >= 0xD800 && point <= 0xDFFF)) {
            return false;
        }
        p += extra + 1;
        if (point >= 0x20 && point < 0x7F && point != '"' && point != '\\') {
            char plain = (char) point;
            purplex_put(&plain, 1);
        } else if (point < 0x10000) {
            purplex_put_escape(point);
        } else {
            point -= 0x10000;
            purplex_put_escape(0xD800 + (point >> 10));
            purplex_put_escape(0xDC00 + (point & 0x3FF));
        }
    }
    purplex_put("\"", 1);
    return true;
}

/* Whether a returned pointer points into the stack: at a local variable of
   the function, which no longer exists once it returned. Reading it may
   still find the right bytes, so it is refused rather than read. */
static bool purplex_on_stack(const void *value) {
    uintptr_t address = (uintptr_t) value;
    return address < purplex_stack_top
        && purplex_stack_top - address < PURPLEX_STACK_SPAN;
}

static void purplex_report_string(char *value) {
    if (value == NULL) {
        purplex_fail("The function returned NULL instead of a string");
    }
    if (purplex_on_stack(value)) {
        purplex_fail("The function returned a pointer to its own local "
                     "variable; return memory from malloc instead");
    }
    if (!purplex_put_string(value)) {
        purplex_fail("The function returned a string that is not valid UTF-8");
    }
    purplex_report();
}

/* A returned array: NULL is allowed only for length 0. */
static void purplex_check_array(const void *value, int length) {
    if (length == PURPLEX_UNSET) {
        purplex_fail("The function did not set *out_len");
    }
    if (length < 0) {
        purplex_fail("The function set *out_len to a negative length");
    }
    if (length > PURPLEX_MAX_ELEMENTS) {
        purplex_fail("Result is too large to grade");
    }
    if (value == NULL && length > 0) {
        purplex_fail("The function returned NULL instead of an array");
    }
    if (purplex_on_stack(value)) {
        purplex_fail("The function returned a pointer to its own local "
                     "variable; return memory from malloc instead");
    }
}

static void purplex_report_int_array(const int *value, int length) {
    purplex_check_array(value, length);
    purplex_put("[", 1);
    for (int i = 0; i < length && !purplex_full; i++) {
        if (i > 0) {
            purplex_put(",", 1);
        }
        purplex_put_int(value[i]);
    }
    purplex_put("]", 1);
    purplex_report();
}

static void purplex_report_double_array(const double *value, int length) {
    purplex_check_array(value, length);
    purplex_put("[", 1);
    for (int i = 0; i < length && !purplex_full; i++) {
        if (i > 0) {
            purplex_put(",", 1);
        }
        purplex_put_double(value[i]);
    }
    purplex_put("]", 1);
    purplex_report();
}

/* Read as bytes: memory that is not a real bool must not trip up the
   compiler's assumption that a bool is 0 or 1. */
static void purplex_report_bool_array(const bool *value, int length) {
    const unsigned char *bytes = (const unsigned char *) value;
    purplex_check_array(value, length);
    purplex_put("[", 1);
    for (int i = 0; i < length && !purplex_full; i++) {
        if (i > 0) {
            purplex_put(",", 1);
        }
        purplex_put_bool(bytes[i] != 0);
    }
    purplex_put("]", 1);
    purplex_report();
}
"""

# One function per test. The record is sent before anything is freed: a
# free() that crashes (the code returned memory it did not malloc) cannot
# cost the test its result. _exit skips atexit handlers and stdio buffers.
_TEST_FUNCTION = """
static void purplex_test___INDEX__(void) {
__LOCALS__    __RESULT_TYPE__ purplex_result = __NAME__(__ARGS__);
    __REPORT__;
__FREE__    _exit(0);
}
"""

# How a result of each return type is reported (__LEN__: its length).
_REPORT: dict[ValueType, str] = {
    ValueType.INT: "purplex_put_int(purplex_result); purplex_report()",
    ValueType.FLOAT: "purplex_put_double(purplex_result); purplex_report()",
    ValueType.BOOL: "purplex_put_bool(purplex_result); purplex_report()",
    ValueType.STR: "purplex_report_string(purplex_result)",
    ValueType.LIST_OF_INT: "purplex_report_int_array(purplex_result, __LEN__)",
    ValueType.LIST_OF_FLOAT: "purplex_report_double_array(purplex_result, __LEN__)",
    ValueType.LIST_OF_BOOL: "purplex_report_bool_array(purplex_result, __LEN__)",
}

_MAIN = """
int main(int argc, char **argv) {
    volatile char probe = 0;
    purplex_stack_top = (uintptr_t) &probe;
    if (argc < 2) {
        return 2;
    }
    switch (atoi(argv[argc - 1])) {
__CASES__    default:
        return 2;
    }
}
"""


def _declarations(
    function_name: str, params: list[tuple[str, ValueType]], returns: ValueType
) -> str:
    """The first part of main.c, which gcc also puts in front of solution.c."""
    includes = "".join(f"#include <{header}>\n" for header in PRELUDE_HEADERS)
    return (
        f"#ifndef {_GUARD}\n"
        f"#define {_GUARD}\n"
        "#define _POSIX_C_SOURCE 200809L\n"
        f"{includes}"
        "/* The function under test, as the problem declares it. */\n"
        f"{_declaration(function_name, params, returns)};\n"
        "#else\n"
    )


def _test_function(
    index: int,
    function_name: str,
    params: list[tuple[str, ValueType]],
    returns: ValueType,
    args: list,
) -> str:
    """The C function that runs test ``index``.

    Raises:
        LiteralError: An input does not fit its parameter's type.
    """
    locals_ = []
    call_args = []
    for position, ((pname, kind), arg) in enumerate(zip(params, args, strict=True)):
        try:
            literal = render_literal(C_LITERALS, kind, arg)
        except LiteralError as error:
            raise LiteralError(
                f"Test {index + 1}, parameter {pname}: {error}"
            ) from None
        element = _LIST_ELEMENT.get(kind)
        if element is None:
            call_args.append(literal)
            continue
        variable = f"purplex_arg{position}"
        if element is ValueType.STR:
            declared = f"static const char* {variable}[]"
        else:
            declared = f"static const {C_ELEMENT_TYPE_NAMES[element]} {variable}[]"
        locals_.append(f"    {declared} = {literal};\n")
        call_args.extend([variable, str(len(arg))])
    if returns in _LIST_ELEMENT:
        locals_.append("    int purplex_out_len = PURPLEX_UNSET;\n")
        call_args.append("&purplex_out_len")
    frees = returns is ValueType.STR or returns in _LIST_ELEMENT
    return (
        _TEST_FUNCTION.replace("__INDEX__", str(index))
        .replace("__LOCALS__", "".join(locals_))
        .replace("__RESULT_TYPE__", _RETURN_TYPE_NAMES[returns])
        .replace("__NAME__", function_name)
        .replace("__ARGS__", ", ".join(call_args))
        .replace("__REPORT__", _REPORT[returns].replace("__LEN__", "purplex_out_len"))
        .replace("__FREE__", "    free(purplex_result);\n" if frees else "")
    )


def _harness(
    function_name: str,
    params: list[tuple[str, ValueType]],
    returns: ValueType,
    all_inputs: list[list],
) -> str:
    """Generate main.c for the given test inputs.

    Raises:
        LiteralError: A test input does not fit the signature.
    """
    functions = []
    cases = []
    for index, args in enumerate(all_inputs):
        if type(args) is not list or len(args) != len(params):
            count = len(args) if type(args) is list else "no"
            raise LiteralError(
                f"Test {index + 1} has {count} input(s), but {function_name} "
                f"takes {len(params)}"
            )
        functions.append(_test_function(index, function_name, params, returns, args))
        cases.append(
            f"    case {index}:\n        purplex_test_{index}();\n        return 2;\n"
        )
    return (
        _declarations(function_name, params, returns)
        + _support()
        + "".join(functions)
        + _MAIN.replace("__CASES__", "".join(cases))
        + "#endif\n"
    )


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
            f"of generated C; the limit is {MAX_HARNESS_CHARS})"
        )
    return harness


# --- Oracle calls -----------------------------------------------------------------

# Reads the arguments (oracle_wire.py). What the host sends always parses; a
# token that does not means the sandbox is broken, not the function.
_CALL_SUPPORT = r"""
static char *purplex_in = NULL;
static size_t purplex_in_size = 0;
static size_t purplex_in_next = 0;

static void purplex_bad_input(void) {
    static const char record[] = "{\"error\":\"The arguments could not be read\","
                                 "\"error_type\":\"SandboxError\"}";
    purplex_send(record, sizeof record - 1);
    _exit(0);
}

static void purplex_read_input(void) {
    size_t capacity = 0;
    for (;;) {
        if (purplex_in_size == capacity) {
            capacity = capacity == 0 ? 65536 : capacity * 2;
            purplex_in = realloc(purplex_in, capacity);
            if (purplex_in == NULL) {
                purplex_bad_input();
            }
        }
        ssize_t got = read(STDIN_FILENO, purplex_in + purplex_in_size,
                           capacity - purplex_in_size);
        if (got < 0) {
            purplex_bad_input();
        }
        if (got == 0) {
            return;
        }
        purplex_in_size += (size_t) got;
    }
}

/* The next line, without its newline. */
static char *purplex_token(void) {
    char *start = purplex_in + purplex_in_next;
    char *end = memchr(start, '\n', purplex_in_size - purplex_in_next);
    if (end == NULL) {
        purplex_bad_input();
    }
    *end = '\0';
    purplex_in_next = (size_t) (end - purplex_in) + 1;
    return start;
}

static int purplex_read_int(void) {
    char *end;
    char *token = purplex_token();
    long value = strtol(token, &end, 10);
    if (end == token || *end != '\0' || value < INT_MIN || value > INT_MAX) {
        purplex_bad_input();
    }
    return (int) value;
}

static double purplex_read_double(void) {
    char *end;
    char *token = purplex_token();
    uint64_t bits = strtoull(token, &end, 16);
    double value;
    if (strlen(token) != 16 || *end != '\0') {
        purplex_bad_input();
    }
    memcpy(&value, &bits, sizeof value);
    return value;
}

static bool purplex_read_bool(void) {
    return strcmp(purplex_token(), "1") == 0;
}

/* Memory for count items; never NULL, also for an empty array. */
static void *purplex_alloc(size_t count, size_t size) {
    void *memory = calloc(count > 0 ? count : 1, size);
    if (memory == NULL) {
        purplex_bad_input();
    }
    return memory;
}

static int purplex_digit(char c) {
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    purplex_bad_input();
    return 0;
}

static const char *purplex_read_string(void) {
    char *token = purplex_token();
    size_t size = strlen(token);
    char *text = purplex_alloc(size / 2 + 1, 1);
    if (size % 2 != 0) {
        purplex_bad_input();
    }
    for (size_t i = 0; i < size / 2; i++) {
        text[i] = (char) (purplex_digit(token[2 * i]) * 16
                          + purplex_digit(token[2 * i + 1]));
    }
    return text;
}

static int purplex_read_length(void) {
    int length = purplex_read_int();
    if (length < 0) {
        purplex_bad_input();
    }
    return length;
}
"""

_READERS: dict[ValueType, str] = {
    ValueType.INT: "purplex_read_int()",
    ValueType.FLOAT: "purplex_read_double()",
    ValueType.BOOL: "purplex_read_bool()",
    ValueType.STR: "purplex_read_string()",
}

_CALL_FUNCTION = """
static void purplex_call(void) {
    purplex_read_input();
__LOCALS__    __RESULT_TYPE__ purplex_result = __NAME__(__ARGS__);
    __REPORT__;
    _exit(0);
}

int main(void) {
    volatile char probe = 0;
    purplex_stack_top = (uintptr_t) &probe;
    purplex_call();
    return 2;
}
"""


def _support() -> str:
    return _HARNESS_SUPPORT.replace("__MAX_RESULT__", str(MAX_RESULT_BYTES)).replace(
        "__MAX_ELEMENTS__", str(MAX_RETURNED_ELEMENTS)
    )


def _oracle_harness(
    function_name: str, params: list[tuple[str, ValueType]], returns: ValueType
) -> str:
    """main.c for one call whose arguments are read at run time."""
    locals_ = []
    call_args = []
    for position, (_, kind) in enumerate(params):
        variable = f"purplex_arg{position}"
        element = _LIST_ELEMENT.get(kind)
        if element is None:
            declared = f"{C_ELEMENT_TYPE_NAMES[kind]} {variable}"
            locals_.append(f"    {declared} = {_READERS[kind]};\n")
            call_args.append(variable)
            continue
        length = f"{variable}_len"
        locals_.append(
            f"    int {length} = purplex_read_length();\n"
            f"    {C_ELEMENT_TYPE_NAMES[element]} *{variable} = "
            f"purplex_alloc((size_t) {length}, sizeof *{variable});\n"
            f"    for (int i = 0; i < {length}; i++) {{\n"
            f"        {variable}[i] = {_READERS[element]};\n"
            "    }\n"
        )
        call_args.extend([variable, length])
    if returns in _LIST_ELEMENT:
        locals_.append("    int purplex_out_len = PURPLEX_UNSET;\n")
        call_args.append("&purplex_out_len")
    call = (
        _CALL_FUNCTION.replace("__LOCALS__", "".join(locals_))
        .replace("__RESULT_TYPE__", _RETURN_TYPE_NAMES[returns])
        .replace("__NAME__", function_name)
        .replace("__ARGS__", ", ".join(call_args))
        .replace("__REPORT__", _REPORT[returns].replace("__LEN__", "purplex_out_len"))
    )
    # Nothing is graded here.
    support = _support().replace(
        "Result is too large to grade", ORACLE_RESULT_TOO_LARGE
    )
    return (
        _declarations(function_name, params, returns)
        + support
        + _CALL_SUPPORT
        + call
        + "#endif\n"
    )


def _build_oracle_job(code: str, function_name: str, signature: str) -> SandboxJob:
    """The C job for one oracle call (``Language.build_oracle_job``).

    Raises:
        ValueError: The function name or signature is not usable in C.
    """
    if not _is_identifier(function_name):
        raise ValueError(f"{function_name!r} cannot be used as a C function name")
    _, params, returns = _parse(signature)
    return SandboxJob(
        student_file=STUDENT_FILE,
        student_source=code,
        harness_file=HARNESS_FILE,
        harness_source=_oracle_harness(function_name, params, returns),
        compile_argv=ORACLE_COMPILE_ARGV,
        run_argv=RUN_ARGV,
        mode=RunMode.CALL,
        address_space_limit=ADDRESS_SPACE_LIMIT,
    )


def _encode_oracle_args(signature: str, args: dict[str, Any]) -> str:
    _, params, _ = _parse(signature)
    return encode_arguments(params, args, check_string=_check_c_string)


def _build_sandbox_job(
    code: str, function_name: str, signature: str, all_inputs: list[list]
) -> SandboxJob:
    """The C sandbox job for one run.

    Raises:
        ValueError: The signature is not usable in C, or a test input does
            not fit it (``LiteralError``), or the inputs are too large.
    """
    if not _is_identifier(function_name):
        raise ValueError(f"{function_name!r} cannot be used as a C function name")
    _, params, returns = _parse(signature)
    harness = _checked_harness(function_name, params, returns, all_inputs)
    return SandboxJob(
        student_file=STUDENT_FILE,
        student_source=code,
        harness_file=HARNESS_FILE,
        harness_source=harness,
        compile_argv=COMPILE_ARGV,
        run_argv=RUN_ARGV,
        mode=RunMode.PER_TEST,
        address_space_limit=ADDRESS_SPACE_LIMIT,
    )


def _explain_compile_error(message: str, signature: str) -> str:
    """Make gcc's and the linker's messages readable.

    Messages about ``solution.c`` are the student's own and are kept as they
    are. Lines that only say where a file was included from or which
    function a message is in, and the linker's own lines, are dropped. A
    diagnostic located in ``main.c`` (the declaration a conflicting
    definition is compared with) keeps only its text. Headers say what to
    change: the expected signature when the definition conflicts with it,
    the function to define when there is none, and that ``main`` must go.
    """
    try:
        expected = _render_signature(signature)
    except ValueError:
        expected = signature
    name_match = _DEF_NAME_RE.match(signature)
    name = name_match.group(1) if name_match else None
    headers: list[str] = []
    kept: list[str] = []
    harness_texts: list[str] = []
    wrong_signature = False
    main_defined = False
    undefined = False
    for line in message.splitlines():
        if _MAIN_DEFINED_RE.search(line):
            main_defined = True
            continue
        undefined_match = _UNDEFINED_RE.search(line)
        if undefined_match is not None:
            undefined = undefined or undefined_match.group("name") == name
            continue
        if _CONTEXT_RE.match(line) or _LINKER_RE.match(line):
            continue
        diagnostic = _DIAGNOSTIC_RE.match(line)
        if diagnostic is not None and diagnostic.group("file") == HARNESS_FILE:
            wrong_signature = True
            text = diagnostic.group("text")
            if text not in harness_texts:
                harness_texts.append(text)
            continue
        if name is not None and re.search(
            rf"conflicting types for ['‘]{re.escape(name)}['’]", line
        ):
            wrong_signature = True
        kept.append(line)
    if main_defined:
        headers.append(
            f"Remove the main function from your code: the tests call {name} directly"
        )
    if undefined:
        headers.append(f"Your code must define the function {expected}")
    if wrong_signature:
        headers.append(f"Your function must have the signature {expected}")
    return "\n".join(headers + kept + harness_texts).strip() or message


def _check_c_string(value: str) -> None:
    """Reject a string that no C string can hold.

    Raises:
        LiteralError: The string contains NUL (a C string ends there) or a
            lone surrogate (no UTF-8 encoding).
    """
    if "\0" in value:
        raise LiteralError("a C string cannot contain the NUL character")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise LiteralError(
            "the string contains a lone surrogate, which has no UTF-8 encoding"
        ) from None


def _check_problem(
    signature: str,
    function_name: str,
    reference_solution: str,
    test_cases: list[dict],
) -> list[tuple[str, str]]:
    """Authoring-time check of a C problem (``Language.check_problem``).

    The signature and test inputs go through the same parsing and literal
    rendering as ``_build_sandbox_job`` (32-bit ints, no NUL in strings,
    harness size), so a problem that passes here can be run. Expected
    outputs must have the declared return type, and an expected string must
    be one a C function can return.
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
                f"{name!r} cannot be used as a C function name (it is not an "
                "identifier, or it is a C keyword or main)",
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
                "The reference solution must define the function "
                f"{_declaration(name, params, returns)}",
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
            expected = check_value(returns, test.get("expected_output"))
            if returns is ValueType.STR:
                _check_c_string(expected)
        except LiteralError as error:
            errors.append(("test_cases", f"Test {index + 1}, expected output: {error}"))
    return errors


_SIGNATURE_FORM = SignatureForm(
    header=_header_text("{returns}", "{name}", "{params}"),
    params={kind: _param_text("{name}", kind) for kind in PORTABLE_VALUE_TYPES},
    returns=_RETURN_TYPE_NAMES,
    # Lists are pointers in C; the picker shows them as arrays.
    type_labels={
        kind: f"{_RETURN_TYPE_NAMES[_LIST_ELEMENT[kind]]}[]"
        if kind in _LIST_ELEMENT
        else _RETURN_TYPE_NAMES[kind]
        for kind in PORTABLE_VALUE_TYPES
    },
    stub=_stub_text("{signature}", "{comment}"),
    reserved_words=C_RESERVED,
    no_params=_NO_PARAMS,
    returned_list_param=_OUT_LEN_PARAM,
)


C = register_language(
    Language(
        key="c",
        label="C",
        fence="c",
        comment_prefix=_COMMENT_PREFIX,
        ace_mode="c_cpp",
        runner_key="c",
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
