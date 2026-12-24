"""Typed source literals for test inputs.

Test inputs are stored as JSON. To run a compiled language, the host writes
each input into the generated harness as a literal of the parameter's
declared type. Escaping bugs here are correctness and security bugs: a string
that breaks out of its literal changes the harness. So values are checked
against the declared ``ValueType`` and rejected, never coerced, when they do
not fit.

The checks are shared by every language; how a language spells a literal is
a ``LiteralSyntax``. Java and C are defined here; another language adds its
own ``LiteralSyntax`` next to them. Pure module: no Django, no ORM.
"""

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from purplex.utils.error_codes import ErrorCode

from .base import ValueType

# Range of the int type in the compiled languages (32-bit two's complement).
INT_MIN = -(2**31)
INT_MAX = 2**31 - 1

# Item type of each portable list type.
ELEMENT_TYPE: dict[ValueType, ValueType] = {
    ValueType.LIST_OF_INT: ValueType.INT,
    ValueType.LIST_OF_FLOAT: ValueType.FLOAT,
    ValueType.LIST_OF_BOOL: ValueType.BOOL,
    ValueType.LIST_OF_STR: ValueType.STR,
}


def display_string(value: str) -> str:
    r"""A string as Java and C write it, for people to read.

    JSON's escapes, with letters of every script as they are ("é") and
    invisible characters as \uXXXX. Not for source code: see LiteralSyntax.
    """
    return "".join(
        char
        if char.isprintable()
        else json.dumps(char)[1:-1].replace("\x7f", "\\u007f")
        for char in json.dumps(value, ensure_ascii=False)
    )


class LiteralError(ValueError):
    """A test input does not fit the declared type, or cannot be written.

    ``code`` names the reason (an ``ErrorCode``) where a value of the right
    type is refused; None where the type is wrong.
    """

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LiteralSyntax:
    """How one language spells a literal of each supported type.

    Each function receives a value that already passed the type check.

    Attributes:
        int_literal: Literal for an int in ``INT_MIN..INT_MAX``.
        float_literal: Exact literal for a float, NaN and infinities included.
        bool_literal: Literal for a bool.
        str_literal: Literal for a str.
        array_literal: ``(element type, rendered elements)`` to the literal
            of a one-dimensional array.
    """

    int_literal: Callable[[int], str]
    float_literal: Callable[[float], str]
    bool_literal: Callable[[bool], str]
    str_literal: Callable[[str], str]
    array_literal: Callable[[ValueType, list[str]], str]


def _describe(value: Any) -> str:
    text = repr(value)
    if len(text) > 60:
        text = text[:57] + "..."
    return f"{type(value).__name__} {text}"


def _float_of_int(value: int) -> float | None:
    """The float a JSON integer stands for; None when it is not exactly one.

    JavaScript writes a double from 2**53 up as its shortest digits padded
    with zeros: 2.0**60 arrives as 1152921504606847000, which is not the
    double's exact value but names no other double.
    """
    try:
        converted = float(value)
    except OverflowError:
        return None
    if int(converted) == value or Decimal(repr(converted)) == value:
        return converted
    return None


def check_value(value_type: ValueType, value: Any) -> Any:
    """Check a JSON value against a declared type.

    Args:
        value_type: The declared type; one of the portable ``ValueType``s.
        value: The decoded JSON value.

    Returns:
        The value to render: unchanged, except that an int given for a
        float is returned as that float (JSON writes ``3.0`` as ``3``).

    Raises:
        LiteralError: The value does not have the declared type, an int is
            outside 32 bits, an int for a float is not a float's value,
            or the type is not one compiled languages support.
    """
    if value_type is ValueType.INT:
        if type(value) is not int:
            raise LiteralError(f"expected an int, got {_describe(value)}")
        if not INT_MIN <= value <= INT_MAX:
            raise LiteralError(
                f"{value} does not fit in a 32-bit int ({INT_MIN} to {INT_MAX})",
                ErrorCode.INT_OUT_OF_RANGE,
            )
        return value
    if value_type is ValueType.FLOAT:
        if type(value) is float:
            return value
        if type(value) is int:
            converted = _float_of_int(value)
            if converted is None:
                raise LiteralError(
                    f"{value} cannot be represented exactly as a float",
                    ErrorCode.FLOAT_NOT_EXACT,
                )
            return converted
        raise LiteralError(f"expected a float, got {_describe(value)}")
    if value_type is ValueType.BOOL:
        if type(value) is not bool:
            raise LiteralError(f"expected a bool, got {_describe(value)}")
        return value
    if value_type is ValueType.STR:
        if type(value) is not str:
            raise LiteralError(f"expected a str, got {_describe(value)}")
        return value
    element_type = ELEMENT_TYPE.get(value_type)
    if element_type is None:
        raise LiteralError(f"type {value_type.value} is not supported")
    if type(value) is not list:
        raise LiteralError(f"expected a {value_type.value}, got {_describe(value)}")
    checked = []
    for position, item in enumerate(value):
        try:
            checked.append(check_value(element_type, item))
        except LiteralError as error:
            raise LiteralError(f"element {position}: {error}", error.code) from None
    return checked


def render_literal(syntax: LiteralSyntax, value_type: ValueType, value: Any) -> str:
    """Render a JSON value as a source literal of the declared type.

    Args:
        syntax: The target language's literal syntax.
        value_type: The declared type of the value.
        value: The decoded JSON value.

    Returns:
        Source text of the literal.

    Raises:
        LiteralError: The value does not fit ``value_type`` (see
            ``check_value``).
    """
    return _render_checked(syntax, value_type, check_value(value_type, value))


def _render_checked(syntax: LiteralSyntax, value_type: ValueType, value: Any) -> str:
    if value_type is ValueType.INT:
        return syntax.int_literal(value)
    if value_type is ValueType.FLOAT:
        return syntax.float_literal(value)
    if value_type is ValueType.BOOL:
        return syntax.bool_literal(value)
    if value_type is ValueType.STR:
        return syntax.str_literal(value)
    element_type = ELEMENT_TYPE[value_type]
    items = []
    for position, item in enumerate(value):
        # A language's spelling may refuse a value the type check allowed
        # (C: a string with NUL); the error names the element, as above.
        try:
            items.append(_render_checked(syntax, element_type, item))
        except LiteralError as error:
            raise LiteralError(f"element {position}: {error}", error.code) from None
    return syntax.array_literal(element_type, items)


# --- Java ----------------------------------------------------------------------

# Java spelling of each portable type.
JAVA_TYPE_NAMES: dict[ValueType, str] = {
    ValueType.INT: "int",
    ValueType.FLOAT: "double",
    ValueType.BOOL: "boolean",
    ValueType.STR: "String",
    ValueType.LIST_OF_INT: "int[]",
    ValueType.LIST_OF_FLOAT: "double[]",
    ValueType.LIST_OF_BOOL: "boolean[]",
    ValueType.LIST_OF_STR: "String[]",
}

# The same, as written in generated harness code: fully qualified, so a class
# the student names String does not replace java.lang.String there. Student
# code can still obscure the package java itself (see the harness comment in
# java.py); grading does not rely on these names.
JAVA_HARNESS_TYPE_NAMES: dict[ValueType, str] = {
    kind: name.replace("String", "java.lang.String")
    for kind, name in JAVA_TYPE_NAMES.items()
}

_JAVA_SIMPLE_ESCAPES = {
    '"': '\\"',
    "\\": "\\\\",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
}


def _java_int(value: int) -> str:
    # -2147483648 is legal: the literal 2147483648 may follow a unary minus.
    return str(value)


def _java_float(value: float) -> str:
    if math.isnan(value):
        return "java.lang.Double.NaN"
    if math.isinf(value):
        return (
            "java.lang.Double.POSITIVE_INFINITY"
            if value > 0
            else "java.lang.Double.NEGATIVE_INFINITY"
        )
    # Hexadecimal floating-point literal: exact, no decimal rounding involved.
    # Java reads Python's form ("0x1.8000000000000p+1", "-0x0.0p+0") as is.
    return value.hex()


def _java_bool(value: bool) -> str:
    return "true" if value else "false"


def _java_str(value: str) -> str:
    """Java string literal for ``value``, in ASCII.

    Java translates unicode escapes (backslash-u) before it splits the source
    into tokens, so an escape for a quote or a line break would end the
    literal early. Characters below 0x80 are therefore never written that
    way: quote, backslash, newline, CR and tab get their simple escapes, other
    control characters and DEL a three-digit octal escape. Everything from
    0x80 up is written as UTF-16 unicode escapes (surrogate pairs above
    U+FFFF), which cannot form any of the characters that end a literal.
    """
    parts = ['"']
    for char in value:
        code = ord(char)
        if char in _JAVA_SIMPLE_ESCAPES:
            parts.append(_JAVA_SIMPLE_ESCAPES[char])
        elif code < 0x20 or code == 0x7F:
            parts.append(f"\\{code:03o}")
        elif code < 0x80:
            parts.append(char)
        elif code <= 0xFFFF:
            parts.append(f"\\u{code:04x}")
        else:
            code -= 0x10000
            parts.append(f"\\u{0xD800 + (code >> 10):04x}")
            parts.append(f"\\u{0xDC00 + (code & 0x3FF):04x}")
    parts.append('"')
    return "".join(parts)


def _java_array(element_type: ValueType, items: list[str]) -> str:
    element = JAVA_HARNESS_TYPE_NAMES[element_type]
    return f"new {element}[] {{{', '.join(items)}}}"


JAVA_LITERALS = LiteralSyntax(
    int_literal=_java_int,
    float_literal=_java_float,
    bool_literal=_java_bool,
    str_literal=_java_str,
    array_literal=_java_array,
)


# --- C ------------------------------------------------------------------------

# C spelling of each portable type as a parameter, element or variable type.
# Array parameters are a pointer to these elements plus a length (see c.py).
C_ELEMENT_TYPE_NAMES: dict[ValueType, str] = {
    ValueType.INT: "int",
    ValueType.FLOAT: "double",
    ValueType.BOOL: "bool",
    ValueType.STR: "const char*",
}

# Bytes written as themselves inside a C string literal: printable ASCII,
# except the quote and the backslash (which would end or escape) and the
# question mark (two of them start a trigraph, which -std=c11 translates
# before anything else: "??/" is a backslash).
_C_PLAIN_BYTES = frozenset(range(0x20, 0x7F)) - {ord('"'), ord("\\"), ord("?")}


def _c_int(value: int) -> str:
    # 2147483648 does not fit in an int, so "-2147483648" would be a long
    # negated; INT_MIN is written the way <limits.h> writes it.
    if value == INT_MIN:
        return "(-2147483647 - 1)"
    return str(value)


def _c_float(value: float) -> str:
    # NAN and INFINITY come from <math.h>; the harness includes it.
    if math.isnan(value):
        return "NAN"
    if math.isinf(value):
        return "INFINITY" if value > 0 else "-INFINITY"
    # Hexadecimal floating constant (C99): exact. C reads Python's form,
    # subnormals ("0x0.0000000000001p-1022") and negative zero included.
    return value.hex()


def _c_bool(value: bool) -> str:
    # true and false come from <stdbool.h>.
    return "true" if value else "false"


def _c_str(value: str) -> str:
    """C string literal for ``value``, in ASCII.

    The string is written as its UTF-8 bytes. A byte that is not printable
    ASCII, and the quote, backslash and question mark, is written as an
    octal escape of exactly three digits: an octal escape ends after three
    digits, so a digit that follows it cannot extend it (a hex escape would
    swallow every hex digit that follows).

    Raises:
        LiteralError: The string contains NUL (a C string ends there), or a
            lone surrogate (it has no UTF-8 encoding).
    """
    if "\0" in value:
        raise LiteralError(
            "a C string cannot contain the NUL character", ErrorCode.NUL_IN_STRING
        )
    try:
        data = value.encode("utf-8")
    except UnicodeEncodeError:
        raise LiteralError(
            "the string contains a lone surrogate, which has no UTF-8 encoding",
            ErrorCode.INVALID_CHARACTER,
        ) from None
    parts = ['"']
    for byte in data:
        parts.append(chr(byte) if byte in _C_PLAIN_BYTES else f"\\{byte:03o}")
    parts.append('"')
    return "".join(parts)


def _c_array(element_type: ValueType, items: list[str]) -> str:
    # The initializer of a static array. C has no empty arrays: an empty one
    # gets a single zero element and is passed with length 0.
    return "{" + ", ".join(items) + "}" if items else "{0}"


C_LITERALS = LiteralSyntax(
    int_literal=_c_int,
    float_literal=_c_float,
    bool_literal=_c_bool,
    str_literal=_c_str,
    array_literal=_c_array,
)
