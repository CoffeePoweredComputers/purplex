"""Argument wire of the call-mode (oracle) harnesses.

A graded run has its test inputs written into the generated harness as source
literals (``literals.py``). An oracle call must not: its arguments are chosen
by students, so they never become source code, and the compiled program must
not depend on them, or it could not be cached. The harness reads them from
standard input instead, in this form, one token per line:

- int: decimal
- float: the 16 hex digits of its IEEE 754 bits, most significant first
- bool: ``0`` or ``1``
- str: the hex digits of its UTF-8 bytes (an empty line for ``""``)
- list: the number of items, then each item

The reader is generated from the same signature, so nothing on the wire says
what type a token has. Every token is made of digits and letters only. Pure
module: no Django, no ORM.
"""

import struct
from collections.abc import Callable
from typing import Any

from .base import ValueType
from .literals import ELEMENT_TYPE, LiteralError, check_value


def encode_arguments(
    params: list[tuple[str, ValueType]],
    args: dict[str, Any],
    check_string: Callable[[str], None] | None = None,
) -> str:
    """Encode one call's arguments for the harness.

    Args:
        params: The function's parameters, in order.
        args: ``{parameter name: JSON value}``.
        check_string: Extra check of every string for a language that cannot
            hold some of them (C and NUL); raises ``LiteralError``.

    Returns:
        The wire text.

    Raises:
        LiteralError: A parameter is missing or unknown, or a value does not
            fit its declared type. The message only repeats what the caller
            sent and the parameter's declared type.
    """
    names = [name for name, _ in params]
    missing = [name for name in names if name not in args]
    if missing:
        raise LiteralError(f"Missing parameter(s): {', '.join(missing)}")
    unknown = sorted(str(name) for name in args if name not in names)
    if unknown:
        raise LiteralError(f"Unknown parameter(s): {', '.join(unknown)}")
    tokens: list[str] = []
    for name, kind in params:
        try:
            value = check_value(kind, args[name])
            element = ELEMENT_TYPE.get(kind)
            if element is None:
                tokens.append(_token(kind, value, check_string))
            else:
                tokens.append(str(len(value)))
                tokens.extend(_token(element, item, check_string) for item in value)
        except LiteralError as error:
            raise LiteralError(f"Parameter '{name}': {error}") from None
    return "".join(f"{token}\n" for token in tokens)


def _token(
    kind: ValueType, value: Any, check_string: Callable[[str], None] | None
) -> str:
    if kind is ValueType.INT:
        return str(value)
    if kind is ValueType.FLOAT:
        return struct.pack(">d", value).hex()
    if kind is ValueType.BOOL:
        return "1" if value else "0"
    if check_string is not None:
        check_string(value)
    try:
        return value.encode("utf-8").hex()
    except UnicodeEncodeError:
        raise LiteralError(
            "the string contains a lone surrogate, which has no UTF-8 encoding"
        ) from None
