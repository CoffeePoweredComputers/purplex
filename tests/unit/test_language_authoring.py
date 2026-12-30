"""The served authoring data must spell code the way the language itself does."""

import itertools

import pytest

from purplex.problems_app.languages import (
    JAVA,
    LANGUAGES,
    PORTABLE_VALUE_TYPES,
    PYTHON,
    C,
)
from purplex.problems_app.services.language_service import LanguageService

pytestmark = [pytest.mark.unit]

COMMENT = "Write the reference solution"


@pytest.fixture
def served(settings):
    """The authoring data of every registered language, by key."""
    settings.ENABLED_PROGRAMMING_LANGUAGES = list(LANGUAGES)
    data = LanguageService.get_language_metadata()
    return {entry["key"]: entry["authoring"] for entry in data["languages"]}


def fill(template: str, **values: str) -> str:
    """Fill a template the way a client does: by replacing the named tokens."""
    for token, value in values.items():
        template = template.replace("{" + token + "}", value)
    return template


def render(signature: dict, name: str, params: list, returns: str) -> str:
    """A signature written from the served data alone."""
    parts = [fill(signature["params"][kind], name=pname) for pname, kind in params]
    if returns.startswith("list[") and signature["returned_list_param"]:
        parts.append(signature["returned_list_param"])
    return fill(
        signature["header"],
        returns=signature["returns"][returns],
        name=name,
        params=", ".join(parts) or signature["no_params"],
    )


def canonical(name: str, params: list, returns: str) -> str:
    inner = ", ".join(f"{pname}: {kind}" for pname, kind in params)
    return f"def {name}({inner}) -> {returns}:"


@pytest.mark.parametrize("key", list(LANGUAGES))
class TestEveryLanguage:
    def test_types_cover_the_signature_types(self, served, key):
        kinds = {kind.value for kind in LANGUAGES[key].value_types}
        signature = served[key]["signature"]

        assert set(signature["params"]) == kinds
        assert set(signature["type_labels"]) == kinds
        assert set(signature["returns"]) <= kinds

    def test_signature_is_the_one_the_server_renders(self, served, key):
        signature = served[key]["signature"]
        kinds = list(signature["params"])
        param_lists = [[], [("a", "int"), ("b", "list[str]")]]
        param_lists += [[("xs", kind)] for kind in kinds]

        for params, returns in itertools.product(param_lists, signature["returns"]):
            expected = LANGUAGES[key].render_signature(canonical("f", params, returns))
            assert render(signature, "f", params, returns) == expected

    def test_a_return_type_left_out_is_refused_by_the_server(self, served, key):
        signature = served[key]["signature"]

        for kind in set(signature["params"]) - set(signature["returns"]):
            with pytest.raises(ValueError):
                LANGUAGES[key].render_signature(canonical("f", [], kind))

    def test_literals_spell_values_as_the_server_does(self, served, key):
        spelling = served[key]["literals"]
        values = [True, False, None]
        items = ", ".join(spelling[name] for name in ("true", "false", "null"))

        assert LANGUAGES[key].format_value(values) == (
            spelling["list_open"] + items + spelling["list_close"]
        )
        assert LANGUAGES[key].format_value([]) == (
            spelling["list_open"] + spelling["list_close"]
        )


@pytest.mark.parametrize("language", [JAVA, C], ids=["java", "c"])
class TestCompiledLanguages:
    def test_stub_is_the_server_stub(self, served, language):
        authoring = served[language.key]
        params = [("xs", "list[int]")]
        stub = fill(
            authoring["stub"],
            signature=render(authoring["signature"], "f", params, "int"),
            comment=COMMENT,
        )

        assert stub == language.signature_stub(canonical("f", params, "int"), COMMENT)

    def test_reserved_words_are_refused_by_the_server(self, served, language):
        words = served[language.key]["signature"]["reserved_words"]

        assert words
        assert not [word for word in words if language.is_identifier(word)]


class TestPythonStub:
    def test_stub_runs(self, served):
        authoring = served["python"]
        stub = fill(
            authoring["stub"],
            signature=render(authoring["signature"], "f", [("x", "int")], "int"),
            comment=COMMENT,
        )

        assert stub == f"def f(x: int) -> int:\n    # {COMMENT}\n    pass"
        assert PYTHON.syntax_precheck(stub) is None

    def test_reserved_words_cannot_name_a_function(self, served):
        for word in served["python"]["signature"]["reserved_words"]:
            assert PYTHON.syntax_precheck(f"def {word}(): pass") is not None


class TestServedValues:
    """The values the client keeps its own copy of today."""

    def test_literals(self, served):
        assert served["python"]["literals"]["true"] == "True"
        assert served["python"]["literals"]["null"] == "None"
        assert served["java"]["literals"] == {
            "true": "true",
            "false": "false",
            "null": "null",
            "list_open": "{",
            "list_close": "}",
            "nan": "Double.NaN",
            "infinity": "Double.POSITIVE_INFINITY",
            "negative_infinity": "Double.NEGATIVE_INFINITY",
        }
        assert served["c"]["literals"] == {
            "true": "true",
            "false": "false",
            "null": "NULL",
            "list_open": "{",
            "list_close": "}",
            "nan": "NAN",
            "infinity": "INFINITY",
            "negative_infinity": "-INFINITY",
        }

    def test_type_labels(self, served):
        kinds = [kind.value for kind in PORTABLE_VALUE_TYPES]
        java = served["java"]["signature"]["type_labels"]
        c = served["c"]["signature"]["type_labels"]

        assert [java[kind] for kind in kinds] == [
            "int",
            "double",
            "boolean",
            "String",
            "int[]",
            "double[]",
            "boolean[]",
            "String[]",
        ]
        assert [c[kind] for kind in kinds] == [
            "int",
            "double",
            "bool",
            "char*",
            "int[]",
            "double[]",
            "bool[]",
            "char*[]",
        ]

    def test_c_cannot_return_a_list_of_strings(self, served):
        signature = served["c"]["signature"]

        assert set(signature["params"]) - set(signature["returns"]) == {"list[str]"}
