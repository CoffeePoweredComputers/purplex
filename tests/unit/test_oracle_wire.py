"""Arguments of Java and C oracle calls: the wire, and the call harnesses."""

import struct

import pytest

from purplex.problems_app.languages import JAVA, PYTHON, C, RunMode
from purplex.problems_app.languages.base import ValueType
from purplex.problems_app.languages.literals import LiteralError
from purplex.problems_app.languages.oracle_wire import encode_arguments

pytestmark = pytest.mark.unit

ALL_TYPES = (
    "def f(a: int, b: float, c: bool, d: str, e: list[int], g: list[float],"
    " h: list[bool], i: list[str]) -> int"
)
ARGS = {
    "a": -5,
    "b": 1.5,
    "c": True,
    "d": 'h\u00e9"\\\n',
    "e": [1, 2],
    "g": [],
    "h": [False],
    "i": ["", "*/"],
}


def encode_one(kind, value):
    return encode_arguments([("x", kind)], {"x": value})


class TestWire:
    @pytest.mark.parametrize("language", [JAVA, C], ids=lambda lang: lang.key)
    def test_every_type_in_signature_order(self, language):
        # Order of the arguments' dict does not matter.
        args = dict(reversed(ARGS.items()))
        assert language.encode_oracle_args(ALL_TYPES, args).split("\n") == [
            "-5",
            struct.pack(">d", 1.5).hex(),
            "1",
            'h\u00e9"\\\n'.encode().hex(),
            *["2", "1", "2"],
            "0",
            *["1", "0"],
            *["2", "", b"*/".hex()],
            "",
        ]

    @pytest.mark.parametrize(
        "text", ["", "\n", "1\n2", "\0", "\r\n", '"; system("id"); //', "\U0001f600"]
    )
    def test_a_string_is_one_line_of_hex(self, text):
        wire = encode_one(ValueType.STR, text)
        assert wire.count("\n") == 1 and wire.endswith("\n")
        assert bytes.fromhex(wire.strip()).decode() == text

    @pytest.mark.parametrize("value", [0.1, -0.0, 5e-324, float("inf"), 3])
    def test_floats_are_exact(self, value):
        wire = bytes.fromhex(encode_one(ValueType.FLOAT, value).strip())
        assert wire == struct.pack(">d", value)

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            ({}, "Missing parameter(s): x, y"),
            ({"x": 1}, "Missing parameter(s): y"),
            ({"x": 1, "y": 2, "z": 3, "a": 4}, "Unknown parameter(s): a, z"),
            ({"x": "1", "y": 2}, "Parameter 'x': expected an int, got str '1'"),
            ({"x": True, "y": 2}, "Parameter 'x': expected an int, got bool True"),
            ({"x": 1, "y": None}, "Parameter 'y': expected an int, got NoneType None"),
            (
                {"x": 2**31, "y": 2},
                "Parameter 'x': 2147483648 does not fit in a 32-bit int "
                "(-2147483648 to 2147483647)",
            ),
        ],
    )
    def test_arguments_that_do_not_fit(self, args, message):
        with pytest.raises(LiteralError) as error:
            encode_arguments([("x", ValueType.INT), ("y", ValueType.INT)], args)
        assert str(error.value) == message

    def test_bad_list_item_is_located(self):
        with pytest.raises(LiteralError, match="Parameter 'x': element 1: expected"):
            encode_one(ValueType.LIST_OF_INT, [1, "2"])

    def test_lone_surrogate(self):
        with pytest.raises(LiteralError, match="lone surrogate"):
            encode_one(ValueType.STR, "\ud800")

    def test_c_refuses_nul_in_strings(self):
        signature = "def f(x: list[str]) -> int"
        with pytest.raises(LiteralError, match="Parameter 'x'"):
            C.encode_oracle_args(signature, {"x": ["a\0b"]})
        assert JAVA.encode_oracle_args(signature, {"x": ["a\0b"]}) == "1\n610062\n"


class TestJobs:
    CODE = {
        "java": "public static int f(int x) { return x; }",
        "c": "int f(int x) { return x; }",
    }

    @pytest.mark.parametrize("language", [JAVA, C], ids=lambda lang: lang.key)
    def test_job(self, language):
        code = self.CODE[language.key]
        job = language.build_oracle_job(code, "f", "def f(x: int) -> int")
        assert job.mode is RunMode.CALL
        assert job.compile_argv
        assert code in job.student_source
        assert code not in job.harness_source
        for placeholder in ("__NAME__", "__ARGS__", "__READS__", "__LOCALS__"):
            assert placeholder not in job.harness_source

    @pytest.mark.parametrize("language", [JAVA, C], ids=lambda lang: lang.key)
    @pytest.mark.parametrize("name", ["f; int g", "f()", "", "int", "a-b"])
    def test_name_cannot_carry_code(self, language, name):
        with pytest.raises(ValueError):
            language.build_oracle_job("", name, "def f(x: int) -> int")

    @pytest.mark.parametrize("language", [JAVA, C], ids=lambda lang: lang.key)
    def test_unsupported_type(self, language):
        with pytest.raises(ValueError):
            language.build_oracle_job("", "f", "def f(x: dict) -> int")

    def test_python_has_none(self):
        assert PYTHON.build_oracle_job is None
        assert PYTHON.encode_oracle_args is None
