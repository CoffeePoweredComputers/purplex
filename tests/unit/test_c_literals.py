"""C literals for test inputs (``languages/literals.py``, C section).

Escaping bugs here are correctness and security bugs: a string that leaves its
literal rewrites the harness. C string literals are checked by decoding them
the way a C11 compiler does: trigraphs first (translation phase 1), then
escape sequences. No compiler is needed; tests/unit/test_c_language.py and
tests/sandbox/test_c_sandbox.py compile them for real.
"""

import math
import random
import re

import pytest

from purplex.problems_app.languages import ValueType
from purplex.problems_app.languages.literals import (
    C_LITERALS,
    INT_MAX,
    INT_MIN,
    LiteralError,
    render_literal,
)

pytestmark = pytest.mark.unit

T = ValueType

_TRIGRAPHS = {
    "=": "#",
    "(": "[",
    "/": "\\",
    ")": "]",
    "'": "^",
    "<": "{",
    "!": "|",
    ">": "}",
    "-": "~",
}


def c(value_type, value):
    return render_literal(C_LITERALS, value_type, value)


def decode_c_string(literal: str) -> str:
    """Decode a C string literal as a C11 compiler would, then as UTF-8."""
    assert literal.startswith('"') and literal.endswith('"'), literal
    # Phase 1: trigraphs.
    text = re.sub(r"\?\?([=(/)'<!>-])", lambda m: _TRIGRAPHS[m.group(1)], literal)
    body = text[1:-1]
    data = bytearray()
    i = 0
    while i < len(body):
        char = body[i]
        assert char != '"', f"unescaped quote ends the literal early: {literal!r}"
        assert char != "\n", "a raw newline cannot be inside a C string literal"
        if char == "\\":
            # Octal: up to three digits, so a fourth digit is a new character.
            octal = re.match(r"[0-7]{1,3}", body[i + 1 :])
            assert octal is not None, f"unexpected escape in {literal!r}"
            data.append(int(octal.group(0), 8))
            i += 1 + len(octal.group(0))
        else:
            assert ord(char) < 0x80, "only ASCII in the generated source"
            data.append(ord(char))
            i += 1
    return data.decode("utf-8")


class TestCStrings:
    @pytest.mark.parametrize(
        "value",
        [
            "",
            "plain text",
            'say "hi"',
            "back\\slash",
            "trigraphs ??/ ??= ??( ??' ??! and ??? end",
            "question?",
            "line\nbreak\r\ttab\x0b\x0c",
            "\x01" + "23",  # octal escape followed by digits
            "\x7f\x1b[0m",
            "café",
            "\U0001f600 and 中文",
            "*/ /* // # include",
        ],
    )
    def test_round_trip(self, value):
        assert decode_c_string(c(T.STR, value)) == value

    def test_ascii_only_and_no_trigraph_can_form(self):
        literal = c(T.STR, "???/??=éx")
        assert literal.isascii()
        assert "??" not in literal
        assert "?" not in literal[1:-1]

    def test_octal_escape_is_always_three_digits(self):
        assert c(T.STR, "\x01" + "7") == '"\\0017"'
        assert c(T.STR, "\t9") == '"\\0119"'

    def test_quote_backslash_question_mark(self):
        assert c(T.STR, '"\\?') == '"\\042\\134\\077"'

    def test_non_ascii_is_utf8_bytes(self):
        assert c(T.STR, "é") == '"\\303\\251"'
        assert c(T.STR, "\U0001f600") == '"\\360\\237\\230\\200"'

    def test_nul_rejected(self):
        with pytest.raises(LiteralError, match="NUL"):
            c(T.STR, "a\0b")

    def test_lone_surrogate_rejected(self):
        with pytest.raises(LiteralError, match="surrogate"):
            c(T.STR, "\ud800")

    def test_random_strings_round_trip(self):
        rng = random.Random(1234)
        alphabet = [chr(n) for n in range(1, 0x80)] + ["é", " ", "\U0001f600"]
        for _ in range(300):
            value = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30)))
            assert decode_c_string(c(T.STR, value)) == value


class TestCNumbers:
    @pytest.mark.parametrize(
        ("value", "literal"),
        [
            (0, "0"),
            (-5, "-5"),
            (INT_MAX, "2147483647"),
            (INT_MIN, "(-2147483647 - 1)"),
            (INT_MIN + 1, "-2147483647"),
        ],
    )
    def test_int(self, value, literal):
        assert c(T.INT, value) == literal

    @pytest.mark.parametrize("value", [INT_MAX + 1, INT_MIN - 1, 2**63])
    def test_int_out_of_range(self, value):
        with pytest.raises(LiteralError, match="32-bit"):
            c(T.INT, value)

    @pytest.mark.parametrize("value", [0.1, -0.0, 1e300, 5e-324, 2.5, -7.0])
    def test_float_is_an_exact_hex_literal(self, value):
        literal = c(T.FLOAT, value)
        assert re.fullmatch(r"-?0x[01]\.[0-9a-f]+p[+-]\d+", literal), literal
        assert float.fromhex(literal) == value
        assert math.copysign(1, float.fromhex(literal)) == math.copysign(1, value)

    def test_float_specials(self):
        assert c(T.FLOAT, math.nan) == "NAN"
        assert c(T.FLOAT, math.inf) == "INFINITY"
        assert c(T.FLOAT, -math.inf) == "-INFINITY"

    def test_int_accepted_for_float(self):
        assert c(T.FLOAT, 3) == (3.0).hex()

    def test_bool(self):
        assert c(T.BOOL, True) == "true"
        assert c(T.BOOL, False) == "false"

    def test_bool_is_not_an_int(self):
        with pytest.raises(LiteralError):
            c(T.INT, True)


class TestCArrays:
    def test_initializers(self):
        assert c(T.LIST_OF_INT, [1, -2, INT_MIN]) == "{1, -2, (-2147483647 - 1)}"
        assert c(T.LIST_OF_BOOL, [True, False]) == "{true, false}"
        assert c(T.LIST_OF_FLOAT, [0.5]) == "{0x1.0000000000000p-1}"
        assert c(T.LIST_OF_STR, ["a?", ""]) == '{"a\\077", ""}'

    @pytest.mark.parametrize(
        "value_type",
        [T.LIST_OF_INT, T.LIST_OF_FLOAT, T.LIST_OF_BOOL, T.LIST_OF_STR],
    )
    def test_empty_array_is_a_one_element_dummy(self, value_type):
        assert c(value_type, []) == "{0}"

    def test_element_errors_name_the_position(self):
        with pytest.raises(LiteralError, match="element 1: .*NUL"):
            c(T.LIST_OF_STR, ["ok", "\0"])
