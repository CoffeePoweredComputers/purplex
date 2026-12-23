"""Typed source literals for test inputs (``languages/literals.py``).

Escaping bugs here are correctness and security bugs: a string that leaves its
literal rewrites the harness. Java string literals are checked by decoding
them the way javac does: unicode escapes first (JLS 3.3), then the string
literal itself (JLS 3.10.5). No JDK is needed.
"""

import math
import random
import re
from decimal import Decimal

import pytest

from purplex.problems_app.languages import ValueType
from purplex.problems_app.languages.literals import (
    INT_MAX,
    INT_MIN,
    JAVA_HARNESS_TYPE_NAMES,
    JAVA_LITERALS,
    JAVA_TYPE_NAMES,
    LiteralError,
    check_value,
    render_literal,
)

pytestmark = pytest.mark.unit

T = ValueType


def java(value_type, value):
    return render_literal(JAVA_LITERALS, value_type, value)


def _java_unicode_preprocess(source: str) -> str:
    """JLS 3.3: a backslash preceded by an even number of contiguous
    backslashes, followed by one or more 'u' and four hex digits, is the
    UTF-16 code unit those digits name."""
    out = []
    i = 0
    backslashes = 0
    while i < len(source):
        ch = source[i]
        if ch == "\\" and backslashes % 2 == 0:
            j = i + 1
            while j < len(source) and source[j] == "u":
                j += 1
            if j > i + 1:
                digits = source[j : j + 4]
                assert re.fullmatch(r"[0-9a-fA-F]{4}", digits), source
                out.append(chr(int(digits, 16)))
                i = j + 4
                backslashes = 0
                continue
        backslashes = backslashes + 1 if ch == "\\" else 0
        out.append(ch)
        i += 1
    return "".join(out)


_SIMPLE = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", "s": " "}
_SIMPLE.update({'"': '"', "'": "'", "\\": "\\"})


def decode_java_string_literal(literal: str) -> str:
    """Decode a Java string literal exactly as javac reads it.

    Fails if the literal ends before its last character or holds a raw line
    terminator, as javac would.
    """
    text = _java_unicode_preprocess(literal)
    assert text[0] == '"', literal
    out = []
    i = 1
    while True:
        ch = text[i]
        assert ch not in "\r\n", f"line break inside literal: {literal!r}"
        if ch == '"':
            assert i == len(text) - 1, f"literal ends early: {literal!r}"
            break
        if ch == "\\":
            nxt = text[i + 1]
            if nxt in _SIMPLE:
                out.append(_SIMPLE[nxt])
                i += 2
                continue
            octal = re.match(r"[0-3][0-7]{0,2}|[0-7]{1,2}", text[i + 1 :])
            assert octal, f"bad escape in {literal!r}"
            out.append(chr(int(octal.group(), 8)))
            i += 1 + len(octal.group())
            continue
        out.append(ch)
        i += 1
    # Java strings are UTF-16; join surrogate pairs back into code points.
    return "".join(out).encode("utf-16-le", "surrogatepass").decode("utf-16-le")


class TestJavaStrings:
    @pytest.mark.parametrize(
        "value",
        [
            "",
            "plain",
            'say "hi"',
            "back\\slash",
            "\\u0022",  # the trap: a literal backslash-u sequence
            "\\\\u0022",
            "\\u000a then more",
            "\\\\\\u0022",
            "line\nbreak",
            "cr\rlf\n",
            "tab\there",
            "nul\0end",
            "\0" + "1",  # octal escape followed by a digit
            "\x01\x07\x1f\x7f",
            "caf\u00e9",
            "\u2028\u2029",  # not line terminators in Java
            "\ufeff",
            "emoji \U0001f600",
            "\U0010ffff",
            "*/ // /* end",
        ],
    )
    def test_round_trip(self, value):
        literal = java(T.STR, value)
        assert decode_java_string_literal(literal) == value

    def test_ascii_only(self):
        literal = java(T.STR, "\u00e9\U0001f600\0\n\"'")
        assert literal.isascii()

    def test_no_unicode_escape_for_ascii(self):
        """Below 0x80, only simple and octal escapes are ever written."""
        for code in range(0x80):
            literal = java(T.STR, chr(code))
            assert "\\u" not in literal.replace("\\\\", ""), (code, literal)

    def test_quote_and_newline_spelling(self):
        assert java(T.STR, '"') == '"\\""'
        assert java(T.STR, "\n") == '"\\n"'
        assert java(T.STR, "\0") == '"\\000"'
        assert java(T.STR, "\\u0022") == '"\\\\u0022"'

    def test_surrogate_pair(self):
        assert java(T.STR, "\U0001f600") == '"\\ud83d\\ude00"'

    def test_random_strings_round_trip(self):
        rng = random.Random(1234)
        alphabet = '"\\u0aA\n\r\t\0\x7f\x1b \u00e9\u2028\U0001f600/*'
        for _ in range(500):
            value = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 12)))
            assert decode_java_string_literal(java(T.STR, value)) == value


class TestJavaNumbers:
    @pytest.mark.parametrize(
        ("value", "literal"),
        [(0, "0"), (-7, "-7"), (INT_MAX, "2147483647"), (INT_MIN, "-2147483648")],
    )
    def test_int(self, value, literal):
        assert java(T.INT, value) == literal

    @pytest.mark.parametrize("value", [INT_MAX + 1, INT_MIN - 1, 2**63, -(2**100)])
    def test_int_out_of_range(self, value):
        with pytest.raises(LiteralError, match="32-bit"):
            java(T.INT, value)

    @pytest.mark.parametrize(
        "value", [0.0, -0.0, 0.1, 1.5, -2.75, 1e300, 5e-324, 1.7976931348623157e308]
    )
    def test_float_is_exact_hex(self, value):
        literal = java(T.FLOAT, value)
        assert re.fullmatch(r"-?0x[0-9a-f]\.[0-9a-f]+p[+-]\d+", literal), literal
        # Java hex float syntax is Python's; the value comes back bit for bit.
        assert float.fromhex(literal) == value
        assert math.copysign(1, float.fromhex(literal)) == math.copysign(1, value)

    def test_float_specials(self):
        assert java(T.FLOAT, math.nan) == "java.lang.Double.NaN"
        assert java(T.FLOAT, math.inf) == "java.lang.Double.POSITIVE_INFINITY"
        assert java(T.FLOAT, -math.inf) == "java.lang.Double.NEGATIVE_INFINITY"

    def test_int_accepted_for_float(self):
        """JSON writes 3.0 as 3, so an int is a float when it is exact."""
        assert java(T.FLOAT, 3) == (3.0).hex()
        assert java(T.FLOAT, 2**60) == float(2**60).hex()

    @pytest.mark.parametrize("number", [2.0**60, -(2.0**60), 2.0**64, 1e20, 1.2e20])
    def test_large_float_as_javascript_writes_it(self, number):
        """JSON.stringify(2 ** 60) is 1152921504606847000."""
        sent = int(Decimal(repr(number)))
        assert java(T.FLOAT, sent) == number.hex()

    @pytest.mark.parametrize("value", [2**53 + 1, 2**60 + 1, 10**400])
    def test_inexact_int_for_float_rejected(self, value):
        with pytest.raises(LiteralError, match="exactly"):
            java(T.FLOAT, value)

    def test_bool(self):
        assert java(T.BOOL, True) == "true"
        assert java(T.BOOL, False) == "false"


class TestJavaArrays:
    def test_int_array(self):
        assert java(T.LIST_OF_INT, [1, -2, INT_MIN]) == (
            "new int[] {1, -2, -2147483648}"
        )

    @pytest.mark.parametrize(
        ("value_type", "literal"),
        [
            (T.LIST_OF_INT, "new int[] {}"),
            (T.LIST_OF_FLOAT, "new double[] {}"),
            (T.LIST_OF_BOOL, "new boolean[] {}"),
            (T.LIST_OF_STR, "new java.lang.String[] {}"),
        ],
    )
    def test_empty_arrays(self, value_type, literal):
        assert java(value_type, []) == literal

    def test_string_array_escapes_each_element(self):
        assert java(T.LIST_OF_STR, ['"', "a"]) == (
            'new java.lang.String[] {"\\"", "a"}'
        )

    def test_float_array(self):
        assert java(T.LIST_OF_FLOAT, [1, 0.5, math.nan]) == (
            f"new double[] {{{(1.0).hex()}, {(0.5).hex()}, java.lang.Double.NaN}}"
        )

    def test_element_errors_name_the_position(self):
        with pytest.raises(LiteralError, match="element 2: expected an int"):
            java(T.LIST_OF_INT, [1, 2, "3"])


class TestTypeMismatch:
    @pytest.mark.parametrize(
        ("value_type", "value"),
        [
            (T.INT, True),  # bool is not an int
            (T.INT, 1.0),
            (T.INT, "1"),
            (T.INT, None),
            (T.FLOAT, True),
            (T.FLOAT, "1.5"),
            (T.FLOAT, None),
            (T.BOOL, 1),
            (T.BOOL, "true"),
            (T.STR, 5),
            (T.STR, None),
            (T.STR, ["a"]),
            (T.LIST_OF_INT, None),
            (T.LIST_OF_INT, (1, 2)),
            (T.LIST_OF_INT, [[1]]),
            (T.LIST_OF_STR, ["a", None]),
            (T.LIST_OF_BOOL, [1, 0]),
            (T.LIST_OF_FLOAT, [True]),
        ],
    )
    def test_rejected_not_coerced(self, value_type, value):
        with pytest.raises(LiteralError, match="expected"):
            java(value_type, value)

    @pytest.mark.parametrize("value_type", [T.LIST, T.TUPLE, T.SET, T.DICT])
    def test_python_only_types_rejected(self, value_type):
        with pytest.raises(LiteralError, match="not supported"):
            check_value(value_type, [])

    def test_literal_error_is_a_value_error(self):
        assert issubclass(LiteralError, ValueError)


class TestTypeNames:
    def test_every_portable_type_has_a_java_name(self):
        from purplex.problems_app.languages import PORTABLE_VALUE_TYPES

        assert set(JAVA_TYPE_NAMES) == set(PORTABLE_VALUE_TYPES)
        assert JAVA_TYPE_NAMES[T.STR] == "String"
        assert JAVA_HARNESS_TYPE_NAMES[T.LIST_OF_STR] == "java.lang.String[]"
        assert JAVA_HARNESS_TYPE_NAMES[T.FLOAT] == "double"
