"""
Unit tests for ``problems_app/languages/signature.py``.

``parse_function_signature`` and the alias tables moved here from
``services/probe_service.py``; the probe tests (test_probe_input_containers.py,
test_probe_input_validation.py) still cover them through probe_service. These
tests cover the branches those miss, and the ``value_type`` mapping.
"""

import pytest

from purplex.problems_app.languages import ValueType
from purplex.problems_app.languages import signature as sig
from purplex.problems_app.services import probe_service

pytestmark = pytest.mark.unit


class TestProbeServiceReexports:
    @pytest.mark.parametrize(
        "name",
        [
            "parse_function_signature",
            "normalize_primitive_type",
            "normalize_container_type",
        ],
    )
    def test_same_object(self, name):
        assert getattr(probe_service, name) is getattr(sig, name)


class TestParseEdgeCases:
    def test_escaped_quote_in_default_keeps_comma_inside_string(self):
        assert sig.parse_function_signature('def f(sep: str = "a\\",", n: int)') == [
            {"name": "sep", "type": 'str = "a\\","'},
            {"name": "n", "type": "int"},
        ]

    def test_escaped_quote_does_not_end_param_list_early(self):
        assert sig.parse_function_signature(
            'def f(s: str = "\\")", n: int) -> int'
        ) == [
            {"name": "s", "type": 'str = "\\")"'},
            {"name": "n", "type": "int"},
        ]

    def test_unterminated_param_list(self):
        assert sig.parse_function_signature("def f(a: int, b: str") == [
            {"name": "a", "type": "int"},
            {"name": "b", "type": "str"},
        ]

    def test_unclosed_bracket_annotation_is_not_a_container(self):
        assert sig.normalize_container_type("list[int") is None


class TestValueType:
    @pytest.mark.parametrize(
        "hint,expected",
        [
            ("int", ValueType.INT),
            ("integer", ValueType.INT),
            ("float", ValueType.FLOAT),
            ("Number", ValueType.FLOAT),
            ("bool", ValueType.BOOL),
            ("str", ValueType.STR),
            ("String", ValueType.STR),
            ("int = 3", ValueType.INT),
            ("list[int]", ValueType.LIST_OF_INT),
            ("List[float]", ValueType.LIST_OF_FLOAT),
            ("list[bool]", ValueType.LIST_OF_BOOL),
            ("list[str] = []", ValueType.LIST_OF_STR),
            ("list", ValueType.LIST),
            ("list[list[int]]", ValueType.LIST),
            ("list[Any]", ValueType.LIST),
            ("tuple[int, ...]", ValueType.TUPLE),
            ("Set[str]", ValueType.SET),
            ("dict[str, int]", ValueType.DICT),
        ],
    )
    def test_mapping(self, hint, expected):
        assert sig.value_type(hint) is expected

    @pytest.mark.parametrize(
        "hint",
        [None, "", "Any", "Optional[int]", "int | None", "int = None", "MyClass"],
    )
    def test_unknown(self, hint):
        assert sig.value_type(hint) is None

    def test_every_primitive_alias_maps(self):
        for alias in sig._PRIMITIVE_ALIASES:
            assert sig.value_type(alias) is not None
            assert sig.value_type(f"list[{alias}]") is not None


class TestParseReturnType:
    @pytest.mark.parametrize(
        "signature,expected",
        [
            ("def f(x: int) -> bool", "bool"),
            ("def f(x: int) -> list[int]:", "list[int]"),
            ("def f() ->  str  :  ", "str"),
            ('def f(s: str = ")") -> int', "int"),
            ("def f(t: tuple = (1, 2)) -> float", "float"),
            ("def f(x: int)", None),
            ("def f(x: int):", None),
            ("def f(x: int) ->", None),
            ("def f(x: int -> int", None),
            ("f", None),
        ],
    )
    def test_parse(self, signature, expected):
        assert sig.parse_return_type(signature) == expected
