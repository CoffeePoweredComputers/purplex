"""Unit tests for LanguageService (programming language metadata)."""

import dataclasses

import pytest

from purplex.problems_app.handlers import get_handler, get_registered_types
from purplex.problems_app.languages import (
    LANGUAGES,
    PORTABLE_VALUE_TYPES,
    PYTHON,
    ValueType,
    base,
)
from purplex.problems_app.services.language_service import LanguageService

pytestmark = [pytest.mark.unit]

# A second language built from the Python entry; only the metadata differs.
FAKE_JAVA = dataclasses.replace(
    PYTHON,
    key="java",
    label="Java",
    fence="java",
    comment_prefix="//",
    ace_mode="java",
    runner_key="java",
    value_types=PORTABLE_VALUE_TYPES,
    supports_suggested_trace=False,
)


class TestPythonEntry:
    def test_python_metadata(self):
        data = LanguageService.get_language_metadata()

        assert data["default"] == "python"
        assert [lang["key"] for lang in data["languages"]] == ["python", "java"]
        assert data["languages"][:1] == [
            {
                "key": "python",
                "label": "Python",
                "ace_mode": "python",
                "comment_prefix": "#",
                "signature_types": [t.value for t in ValueType],
                "features": {"suggested_trace": True},
            }
        ]

    def test_every_problem_type_listed_with_handler_languages(self):
        problem_types = LanguageService.get_language_metadata()["problem_types"]

        assert set(problem_types) == set(get_registered_types())
        for problem_type, keys in problem_types.items():
            assert keys == list(get_handler(problem_type).SUPPORTED_LANGUAGES)
            assert keys == ["python"]

    def test_listed_languages_are_registered(self):
        data = LanguageService.get_language_metadata()
        keys = {lang["key"] for lang in data["languages"]}

        assert keys == set(LANGUAGES)
        for supported in data["problem_types"].values():
            assert set(supported) <= keys


class TestLanguageDefaults:
    def test_new_language_defaults_to_portable_types_without_trace(self):
        fields = {f.name: f for f in dataclasses.fields(base.Language)}

        assert fields["value_types"].default == PORTABLE_VALUE_TYPES
        assert fields["supports_suggested_trace"].default is False

    def test_portable_types_are_scalars_and_flat_lists(self):
        assert [t.value for t in PORTABLE_VALUE_TYPES] == [
            "int",
            "float",
            "bool",
            "str",
            "list[int]",
            "list[float]",
            "list[bool]",
            "list[str]",
        ]


class TestSecondLanguage:
    @pytest.fixture
    def java_registered(self, monkeypatch):
        monkeypatch.setitem(base._REGISTRY, "java", FAKE_JAVA)
        monkeypatch.setattr(
            type(get_handler("debug_fix")), "SUPPORTED_LANGUAGES", ("python", "java")
        )

    def test_reads_registry_and_handlers(self, java_registered):
        data = LanguageService.get_language_metadata()

        java = next(lang for lang in data["languages"] if lang["key"] == "java")
        assert java == {
            "key": "java",
            "label": "Java",
            "ace_mode": "java",
            "comment_prefix": "//",
            "signature_types": [t.value for t in PORTABLE_VALUE_TYPES],
            "features": {"suggested_trace": False},
        }
        assert data["problem_types"]["debug_fix"] == ["python", "java"]
        assert data["problem_types"]["eipl"] == ["python"]
