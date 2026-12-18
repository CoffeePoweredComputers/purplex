"""
Unit tests for the programming language registry (``problems_app/languages/``).

The Python entry wraps logic that used to live at its call sites; each test
checks the registry against that previous behavior on representative inputs.
"""

import keyword
import re
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.languages import (
    DEFAULT_LANGUAGE,
    LANGUAGE_CHOICES,
    LANGUAGES,
    PYTHON,
    Language,
    get_language,
    language_for,
    register_language,
)
from purplex.problems_app.services.ai_generation_service import (
    _variation_system_prompt,
)
from tests.factories import DebugFixProblemFactory, ProbeableCodeProblemFactory

pytestmark = pytest.mark.unit

PY = LANGUAGES["python"]


def _old_extract_name(code: str) -> str | None:
    """The regex formerly inlined in SpecProblem.save() and its three copies."""
    match = re.match(r"def\s+(\w+)\s*\(", code)
    return match.group(1) if match else None


def _old_split(content: str) -> list[str]:
    """The unfenced-output fallback formerly inlined in ai_generation_service."""
    parts = content.split("def ")
    code_blocks = []
    for part in parts[1:]:  # Skip first empty part
        code_blocks.append("def " + part.strip())
    return code_blocks


def _old_compile_check(code: str) -> str | None:
    """The syntax check formerly inlined in the debug_fix/probeable_code handlers."""
    try:
        compile(code, "<string>", "exec")
    except SyntaxError as e:
        return f"Syntax error: {e.msg} (line {e.lineno})"
    return None


class TestRegistry:
    def test_registered_languages(self):
        assert list(LANGUAGES) == ["python", "java", "c"]

    def test_default_is_python(self):
        assert DEFAULT_LANGUAGE == "python"
        assert DEFAULT_LANGUAGE in LANGUAGES

    def test_choices_match_registry(self):
        assert LANGUAGE_CHOICES == [
            ("python", "Python"),
            ("java", "Java"),
            ("c", "C"),
        ]

    def test_python_attributes(self):
        assert isinstance(PY, Language)
        assert PY.key == "python"
        assert PY.label == "Python"
        assert PY.fence == "python"
        assert PY.comment_prefix == "#"
        assert PY.ace_mode == "python"
        assert PY.runner_key == "python"

    def test_keys_match_entries(self):
        for key, lang in LANGUAGES.items():
            assert lang.key == key

    def test_registry_is_read_only(self):
        with pytest.raises(TypeError):
            LANGUAGES["java"] = PY  # type: ignore[index]

    def test_get_language(self):
        assert get_language("python") is PY

    def test_package_exports_python_entry(self):
        assert PYTHON is PY

    def test_duplicate_registration_rejected(self):
        with pytest.raises(ValueError, match="already registered"):
            register_language(PY)
        assert list(LANGUAGES) == ["python", "java", "c"]
        assert LANGUAGE_CHOICES == [
            ("python", "Python"),
            ("java", "Java"),
            ("c", "C"),
        ]

    @pytest.mark.parametrize("key", ["rust", "C", "Java", "Python", "", None])
    def test_get_language_unknown_raises(self, key):
        with pytest.raises(ValueError, match="Unknown programming language"):
            get_language(key)


class TestLanguageFor:
    def test_problem_with_field(self):
        assert language_for(SimpleNamespace(programming_language="python")) is PY

    def test_none_uses_default(self):
        assert language_for(None) is PY

    def test_object_without_string_field_uses_default(self):
        assert language_for(MagicMock()) is PY

    def test_unknown_language_raises(self):
        with pytest.raises(ValueError):
            language_for(SimpleNamespace(programming_language="cobol"))


class TestPythonIsIdentifier:
    """Formerly ``function_name.isidentifier()`` in ``SpecProblem.clean()``."""

    @pytest.mark.parametrize(
        "name",
        [
            "f",
            "double",
            "_private",
            "snake_case_2",
            "CamelCase",
            "__dunder__",
            "café",
            # Keywords are lexically identifiers; clean() never rejected them.
            "def",
            "class",
            "None",
        ],
    )
    def test_agrees_with_isidentifier(self, name):
        assert PY.is_identifier(name) is name.isidentifier()

    @pytest.mark.parametrize(
        "name", ["", "2fast", "has space", "dash-name", "dot.name", "f()", "x\n"]
    )
    def test_invalid(self, name):
        assert PY.is_identifier(name) is False
        assert name.isidentifier() is False

    def test_keywords_unchanged(self):
        for kw in keyword.kwlist:
            assert PY.is_identifier(kw) is kw.isidentifier()


class TestPythonDefinesFunction:
    """Formerly ``f"def {name}" in code`` in the variation filter."""

    @pytest.mark.parametrize(
        "code,name",
        [
            ("def double(x):\n    return x * 2", "double"),
            ("def doubled(x):\n    return x * 2", "double"),
            ("def  double(x):\n    return x", "double"),
            ("x = 1", "double"),
            ("async def double(x):\n    return x", "double"),
            ("class double:\n    pass", "double"),
            ("", "double"),
        ],
    )
    def test_agrees_with_substring_check(self, code, name):
        assert PY.defines_function(code, name) is (f"def {name}" in code)

    def test_present_and_absent(self):
        assert PY.defines_function("def f(x):\n    return x", "f")
        assert not PY.defines_function("def g(x):\n    return x", "f")


class TestPythonExtractFunctionName:
    """Formerly ``re.match(r"def\\s+(\\w+)\\s*\\(", code)`` at four sites."""

    @pytest.mark.parametrize(
        "code",
        [
            "def double(x):\n    return x * 2",
            "def  spaced  (x): pass",
            "def\tf(x): pass",
            "def café(x): pass",
            "def _p(x): pass",
            "  def f(x): pass",
            "async def f(x): pass",
            "class f: pass",
            "# comment\ndef f(x): pass",
            "def f: pass",
            "def (x): pass",
            "",
        ],
    )
    def test_agrees_with_regex(self, code):
        assert PY.extract_function_name(code) == _old_extract_name(code)

    def test_present_and_absent(self):
        assert PY.extract_function_name("def f(x):\n    return x") == "f"
        assert PY.extract_function_name("x = 1") is None


class TestPythonSplitFunctions:
    @pytest.mark.parametrize(
        "content",
        [
            "def a(x):\n    return x\n\ndef b(y):\n    return y\n",
            "Here you go:\ndef a(x):\n    return x",
            "no functions here",
            "",
            "def a(x):\n    undef b\n",
        ],
    )
    def test_agrees_with_old_split(self, content):
        assert PY.split_functions(content) == _old_split(content)


class TestPythonFunctionStub:
    def test_stub(self):
        assert PY.function_stub("double", "implementation 2") == (
            "def double(...):\n    # implementation 2"
        )


class TestPythonSyntaxPrecheck:
    """Formerly the inline ``compile()`` check in the code handlers."""

    @pytest.mark.parametrize(
        "code",
        [
            "def f(x):\n    return x * 2\n",
            "x = 1",
            "",
            "def broken(:\n    pass\n",
            "def f(x)\n    return x\n",
            "def f(x):\nreturn x\n",
            "if True:\n    x = (1,\n",
        ],
    )
    def test_agrees_with_compile(self, code):
        assert PY.syntax_precheck(code) == _old_compile_check(code)

    def test_valid_returns_none(self):
        assert PY.syntax_precheck("def f(x):\n    return x\n") is None

    def test_error_message_format(self):
        error = PY.syntax_precheck("def broken(:\n    pass\n")
        assert error is not None
        assert error.startswith("Syntax error: ")
        assert "(line 1)" in error


class TestPythonRenderSignature:
    @pytest.mark.parametrize(
        "sig", ["def f(x: int) -> int:", "def g(a: list[int], b: str) -> bool:"]
    )
    def test_identity(self, sig):
        assert PY.render_signature(sig) == sig


class TestCallSitesUnchanged:
    """The moved call sites behave as before for Python."""

    @pytest.mark.parametrize("type_name", ["debug_fix", "probeable_code"])
    def test_handler_syntax_error_message(self, type_name):
        code = "def broken(:\n    pass\n"
        result = get_handler(type_name).validate_input(code, None)
        assert result.is_valid is False
        assert result.error == _old_compile_check(code)

    @pytest.mark.parametrize(
        "type_name,factory",
        [
            ("debug_fix", DebugFixProblemFactory),
            ("probeable_code", ProbeableCodeProblemFactory),
        ],
    )
    def test_handler_config_language(self, type_name, factory):
        problem = factory.build()
        assert problem.programming_language == "python"
        config = get_handler(type_name).get_problem_config(problem)
        assert config["input"]["language"] == "python"

    def test_variation_prompt_single(self):
        assert _variation_system_prompt("double", 1) == (
            "\nCreate exactly one implementation of a function called double "
            "based on the user's description.\n"
            "The function should match this problem:\n\n"
            "Guidelines:\n"
            "1. Make the code beginner-friendly and avoid unnecessary built-in "
            "functions\n"
            "2. The function MUST be named exactly: double. If it is not the "
            "grading mechanism will fail.\n"
            "3. Return only the function implementation, no additional text or "
            "comments\n\n"
            "Format your response as:\n"
            "```python\ndef double(...):\n    # implementation\n```\n"
        )

    def test_variation_prompt_stubs(self):
        prompt = _variation_system_prompt("double", 5, PY)
        assert prompt.endswith(
            "Format your response as:\n"
            + "".join(
                f"```python\ndef double(...):\n    # implementation {i}\n```\n"
                for i in range(1, 6)
            )
        )
        assert prompt == _variation_system_prompt("double", 5)
