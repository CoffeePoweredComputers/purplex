"""Typed source literals for test inputs.

Test inputs are stored as JSON. To run a compiled language, the host writes
each input into the generated harness as a literal of the parameter's
declared type. Escaping bugs here are correctness and security bugs: a string
that breaks out of its literal changes the harness. So values are checked
against the declared ``ValueType`` and rejected, never coerced, when they do
not fit.

The checks are shared by every language; how a language spells a literal is
a ``LiteralSyntax``. Java is defined here; another language adds its own
``LiteralSyntax`` next to it. Pure module: no Django, no ORM.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .base import ValueType

# Range of the int type in the compiled languages (32-bit two's complement).
INT_MIN = -(2**31)
INT_MAX = 2**31 - 1

_ELEMENT_TYPE: dict[ValueType, ValueType] = {
    ValueType.LIST_OF_INT: ValueType.INT,
    ValueType.LIST_OF_FLOAT: ValueType.FLOAT,
    ValueType.LIST_OF_BOOL: ValueType.BOOL,
    ValueType.LIST_OF_STR: ValueType.STR,
}


class LiteralError(ValueError):
    """A test input does not fit the declared type, or cannot be written."""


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
            outside 32 bits, an int for a float is not exactly representable,
            or the type is not one compiled languages support.
    """
    if value_type is ValueType.INT:
        if type(value) is not int:
            raise LiteralError(f"expected an int, got {_describe(value)}")
        if not INT_MIN <= value <= INT_MAX:
            raise LiteralError(
                f"{value} does not fit in a 32-bit int ({INT_MIN} to {INT_MAX})"
            )
        return value
    if value_type is ValueType.FLOAT:
        if type(value) is float:
            return value
        if type(value) is int:
            try:
                converted = float(value)
            except OverflowError:
                converted = None
            if converted is None or int(converted) != value:
                raise LiteralError(f"{value} cannot be represented exactly as a float")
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
    element_type = _ELEMENT_TYPE.get(value_type)
    if element_type is None:
        raise LiteralError(f"type {value_type.value} is not supported")
    if type(value) is not list:
        raise LiteralError(f"expected a {value_type.value}, got {_describe(value)}")
    checked = []
    for position, item in enumerate(value):
        try:
            checked.append(check_value(element_type, item))
        except LiteralError as error:
            raise LiteralError(f"element {position}: {error}") from None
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
    element_type = _ELEMENT_TYPE[value_type]
    return syntax.array_literal(
        element_type,
        [_render_checked(syntax, element_type, item) for item in value],
    )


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
