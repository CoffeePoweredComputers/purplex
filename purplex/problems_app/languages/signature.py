"""Parsing of the canonical function signature.

Every problem stores its signature as a Python ``def`` string in
``function_signature``, whatever its programming language. This module splits
that string into parameters and maps type hints to canonical kinds and to the
neutral ``ValueType``. Pure module: no Django, no ORM.

Moved from ``services/probe_service.py`` unchanged; ``probe_service`` imports
it from here.
"""

from typing import Any

from .base import ValueType

# Primitive type hints that probe inputs are checked against. Keys are lowercase
# aliases; values are canonical kinds. Must stay in sync with PRIMITIVE_ALIASES
# in purplex/client/src/components/activities/inputs/shared/probeArgs.ts.
_PRIMITIVE_ALIASES: dict[str, str] = {
    "int": "int",
    "integer": "int",
    "float": "float",
    "number": "float",
    "bool": "bool",
    "boolean": "bool",
    "str": "str",
    "string": "str",
}


_OPENERS = {"(": ")", "[": "]", "{": "}"}
_CLOSERS = frozenset(_OPENERS.values())


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    """Split ``text`` on ``sep`` where it is not nested or quoted.

    Brackets ``()``, ``[]`` and ``{}`` raise the nesting depth; single- and
    double-quoted strings (with backslash escapes) are skipped. Unbalanced
    input is tolerated: depth never drops below zero.

    Args:
        text: Text to split, such as a parameter list.
        sep: Single-character separator.

    Returns:
        The pieces between top-level separators, unstripped.
    """
    parts: list[str] = []
    depth = 0
    quote: str | None = None
    current: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            current.append(ch)
            if ch == "\\" and i + 1 < len(text):
                current.append(text[i + 1])
                i += 1
            elif ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            current.append(ch)
        elif ch in _OPENERS:
            depth += 1
            current.append(ch)
        elif ch in _CLOSERS:
            depth = max(depth - 1, 0)
            current.append(ch)
        elif ch == sep and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    parts.append("".join(current))
    return parts


def _extract_params_str(signature: str) -> str | None:
    """Return the text between the signature's outermost parentheses.

    Scans from the first ``(`` to its matching ``)``, so parentheses inside
    defaults (``x: tuple = (1, 2)``) do not end the parameter list early.

    Args:
        signature: Function signature like ``"f(x: int) -> bool"``.

    Returns:
        The parameter list text, or None when there is no ``(``.
    """
    open_idx = signature.find("(")
    if open_idx == -1:
        return None
    depth = 0
    quote: str | None = None
    i = open_idx
    while i < len(signature):
        ch = signature[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch in _OPENERS:
            depth += 1
        elif ch in _CLOSERS:
            depth -= 1
            if depth == 0:
                return signature[open_idx + 1 : i]
        i += 1
    # Unterminated: take everything after "(".
    return signature[open_idx + 1 :]


def parse_function_signature(signature: str) -> list[dict[str, str]]:
    """
    Parse function signature to extract parameter names and types.

    Parameters are split on top-level commas only, so bracketed annotations
    such as ``dict[str, int]`` or ``tuple[int, str]`` and bracketed defaults
    stay one parameter (issue #160). The type keeps any default text
    (``"int = 3"``); normalize_primitive_type and normalize_container_type
    strip it.

    Args:
        signature: Function signature like "f(x: int, y: str) -> bool"

    Returns:
        List of dicts with 'name' and 'type' keys
    """
    params_str = _extract_params_str(signature)
    if params_str is None:
        return []

    params_str = params_str.strip()
    if not params_str:
        return []

    params = []
    for param in _split_top_level(params_str):
        param = param.strip()
        if not param:
            continue  # trailing comma
        # Typed only when the colon comes before any default, so an untyped
        # default containing a colon (sep="a:b") stays one name (mirrors
        # parseSignatureParams in probeArgs.ts)
        colon = param.find(":")
        equals = param.find("=")
        if colon != -1 and (equals == -1 or colon < equals):
            name, type_hint = param[:colon], param[colon + 1 :]
            params.append({"name": name.strip(), "type": type_hint.strip()})
        else:
            name = param.split("=", 1)[0]
            params.append({"name": name.strip(), "type": "Any"})

    return params


def parse_return_type(signature: str) -> str | None:
    """Return the return annotation of a signature.

    Reads the text after ``->`` that follows the parameter list, dropping a
    trailing ``:`` (``"def f(x: int) -> list[int]:"`` gives ``"list[int]"``).

    Args:
        signature: Function signature like ``"def f(x: int) -> bool"``.

    Returns:
        The stripped annotation, or None when the signature has no parameter
        list, an unterminated one, or no ``->`` annotation after it.
    """
    params = _extract_params_str(signature)
    if params is None:
        return None
    close = signature.find("(") + 1 + len(params)
    if close >= len(signature) or signature[close] != ")":
        return None
    rest = signature[close + 1 :].strip()
    if not rest.startswith("->"):
        return None
    annotation = rest[2:].strip()
    if annotation.endswith(":"):
        annotation = annotation[:-1].rstrip()
    return annotation or None


def normalize_primitive_type(type_hint: str | None) -> str | None:
    """Map a parameter type hint to a canonical primitive kind.

    Text after ``=`` (a default value) is dropped, then the hint is stripped,
    lowercased and looked up in the alias table. A ``None`` default marks an
    implicit ``Optional`` and is not checked, matching ``Optional[T]``.

    Args:
        type_hint: Raw type hint such as ``"int"``, ``"Number"`` or ``"int = 3"``.

    Returns:
        One of ``"int"``, ``"float"``, ``"bool"``, ``"str"``, or None when the
        hint is missing or not a checked primitive (``Any``, ``list[int]``, ...).
    """
    if not type_hint:
        return None
    base, _, default = type_hint.partition("=")
    if default.strip() == "None":
        return None
    return _PRIMITIVE_ALIASES.get(base.strip().lower())


_CONTAINER_ALIASES: dict[str, str] = {
    "list": "list",
    "tuple": "tuple",
    "set": "set",
    "dict": "dict",
}


def _split_type_hint(type_hint: str | None) -> str | None:
    """Drop a default from a type hint; None for missing or implicit Optional.

    Args:
        type_hint: Raw type hint such as ``"list[int] = []"``.

    Returns:
        The stripped annotation, or None when the hint is empty or the default
        is ``None`` (an implicit ``Optional``, which is not checked).
    """
    if not type_hint:
        return None
    # "=" never appears inside an annotation, but may appear in a default
    # string, so split at the first top-level "=" only.
    base = _split_top_level(type_hint, "=")[0]
    default = type_hint[len(base) + 1 :] if len(base) < len(type_hint) else ""
    if default.strip() == "None":
        return None
    base = base.strip()
    return base or None


def normalize_container_type(type_hint: str | None) -> dict[str, Any] | None:
    """Map a parameter type hint to a one-level container description.

    Recognises ``list``, ``tuple``, ``set`` and ``dict`` (and the ``typing``
    aliases ``List``, ``Tuple``, ``Set``, ``Dict``; case-insensitive), bare or
    subscripted. Item, key and value kinds are canonical primitive kinds from
    the alias table, or None when the argument is not a primitive (nested
    containers, ``Any``, classes), in which case only the shape is checked.

    ``tuple[T]`` and ``tuple[T, ...]`` are treated as homogeneous tuples of
    ``T``. A fixed-shape tuple such as ``tuple[int, str]`` is checked as shape
    only (no per-position checks).

    ``Optional[...]``, ``X | None`` and a ``None`` default are not containers
    here, so they stay unchecked.

    Args:
        type_hint: Raw type hint such as ``"list[int]"`` or ``"Dict[str, int]"``.

    Returns:
        None when the hint is not a checked container, otherwise
        ``{"kind": "list"|"tuple"|"set", "item": kind|None}`` or
        ``{"kind": "dict", "key": kind|None, "value": kind|None}``.
    """
    base = _split_type_hint(type_hint)
    if base is None:
        return None
    if len(_split_top_level(base, "|")) > 1:
        return None

    bracket = base.find("[")
    if bracket == -1:
        head, args = base, None
    else:
        if not base.endswith("]"):
            return None
        head, args = base[:bracket], base[bracket + 1 : -1]

    kind = _CONTAINER_ALIASES.get(head.strip().lower())
    if kind is None:
        return None

    arg_list = [a.strip() for a in _split_top_level(args)] if args is not None else []

    def _primitive(arg: str) -> str | None:
        return _PRIMITIVE_ALIASES.get(arg.lower())

    if kind == "dict":
        if len(arg_list) == 2:
            return {
                "kind": "dict",
                "key": _primitive(arg_list[0]),
                "value": _primitive(arg_list[1]),
            }
        return {"kind": "dict", "key": None, "value": None}

    item = None
    if len(arg_list) == 1 or (
        kind == "tuple" and len(arg_list) == 2 and arg_list[1] == "..."
    ):
        item = _primitive(arg_list[0])
    return {"kind": kind, "item": item}


_LIST_OF: dict[str, ValueType] = {
    "int": ValueType.LIST_OF_INT,
    "float": ValueType.LIST_OF_FLOAT,
    "bool": ValueType.LIST_OF_BOOL,
    "str": ValueType.LIST_OF_STR,
}

_PYTHON_CONTAINERS: dict[str, ValueType] = {
    "list": ValueType.LIST,
    "tuple": ValueType.TUPLE,
    "set": ValueType.SET,
    "dict": ValueType.DICT,
}


def value_type(type_hint: str | None) -> ValueType | None:
    """Map a parameter type hint to a neutral ``ValueType``.

    Built on normalize_primitive_type and normalize_container_type, so it
    accepts the same aliases and drops defaults the same way. A list whose
    item is a primitive kind maps to its ``LIST_OF_*`` member; any other
    list, tuple, set or dict maps to the Python-only container member.

    Args:
        type_hint: Raw type hint such as ``"int"``, ``"List[str]"`` or
            ``"dict[str, int]"``.

    Returns:
        The matching ``ValueType``, or None when the hint is missing or not
        understood (``Any``, ``Optional[...]``, classes, a ``None`` default).
    """
    kind = normalize_primitive_type(type_hint)
    if kind is not None:
        return ValueType(kind)
    spec = normalize_container_type(type_hint)
    if spec is None:
        return None
    if spec["kind"] == "list" and spec["item"] is not None:
        return _LIST_OF[spec["item"]]
    return _PYTHON_CONTAINERS[spec["kind"]]
