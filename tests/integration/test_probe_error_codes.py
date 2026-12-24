"""Every refusal of a probe or a Refute test names a code the client translates.

Each case checks the whole contract at once: the code and its values, and that
all six locales have a message for the code with exactly those placeholders.
"""

import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache

from purplex.embed.services import demo_limits
from purplex.problems_app.services.probe_service import ProbeService
from purplex.utils.error_codes import ErrorCode
from tests.factories import (
    EiplProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    RefuteProblemFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

ORACLE_CALL = "purplex.problems_app.services.oracle_service.OracleService.call"
LOCALES = Path(django_settings.BASE_DIR) / "purplex/client/src/i18n/locales"
LOCALE_CODES = ("en", "es", "hi", "te", "zh", "mi")
INT_SIGNATURE = "def f(n: int) -> int:"

ENDPOINTS = pytest.mark.parametrize(
    "factory, path",
    [
        (ProbeableCodeProblemFactory, "probe"),
        (ProbeableSpecProblemFactory, "probe"),
        (RefuteProblemFactory, "test-counterexample"),
    ],
    ids=["probeable_code", "probeable_spec", "refute"],
)
LANGUAGES = pytest.mark.parametrize("language", ["python", "java", "c"])


@pytest.fixture(autouse=True)
def languages_enabled(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]
    cache.clear()
    with patch(
        "purplex.problems_app.services.oracle_service.OracleService.compile_error",
        return_value=None,
    ):
        yield


@pytest.fixture(scope="module")
def messages():
    return {
        code: json.loads((LOCALES / code / "common.json").read_text("utf-8"))["errors"][
            "api"
        ]
        for code in LOCALE_CODES
    }


@pytest.fixture
def assert_translated(messages):
    def check(response, code, params):
        assert response.data["code"] == code, response.data
        assert response.data.get("error_params", {}) == params
        assert response.data["error"]
        for locale, texts in messages.items():
            assert code in texts, f"{locale} has no message for {code}"
            placeholders = set(re.findall(r"\{(\w+)\}", texts[code]))
            assert placeholders == set(params), (locale, code)

    return check


def make(factory, language, signature):
    flags = {} if language == "python" else {language: True}
    return factory(is_active=True, **flags, function_signature=signature)


def post(client, path, slug, value):
    # json.dumps escapes a lone surrogate, which the test client's own
    # renderer cannot encode.
    return client.post(
        f"/api/problems/{slug}/{path}/",
        json.dumps({"input": value}),
        content_type="application/json",
    )


@ENDPOINTS
class TestRefusedRequests:
    def test_unknown_problem(
        self, authenticated_client, factory, path, assert_translated
    ):
        response = post(authenticated_client, path, "nope", {"n": 1})
        assert response.status_code == 404
        assert_translated(response, ErrorCode.NOT_FOUND, {})

    def test_other_problem_type(
        self, authenticated_client, factory, path, assert_translated
    ):
        problem = EiplProblemFactory(is_active=True)
        response = post(authenticated_client, path, problem.slug, {"n": 1})
        assert response.status_code == 400
        code = {
            "probe": ErrorCode.NOT_PROBEABLE,
            "test-counterexample": ErrorCode.NOT_REFUTABLE,
        }[path]
        assert_translated(response, code, {})

    def test_input_that_is_no_object(
        self, authenticated_client, factory, path, assert_translated
    ):
        problem = make(factory, "python", INT_SIGNATURE)
        response = post(authenticated_client, path, problem.slug, "text")
        assert response.status_code == 400
        assert_translated(response, ErrorCode.INVALID_INPUT, {})

    @LANGUAGES
    @pytest.mark.parametrize(
        "value, code, params",
        [
            ({}, ErrorCode.MISSING_PARAMETERS, {"names": "n"}),
            ({"n": 1, "z": 2}, ErrorCode.UNKNOWN_PARAMETERS, {"names": "z"}),
            ({"n": "1"}, ErrorCode.WRONG_TYPE, {"name": "n", "type": "int"}),
        ],
        ids=["missing", "unknown", "type"],
    )
    def test_arguments(
        self,
        authenticated_client,
        factory,
        path,
        language,
        value,
        code,
        params,
        assert_translated,
    ):
        problem = make(factory, language, INT_SIGNATURE)
        response = post(authenticated_client, path, problem.slug, value)
        assert response.status_code == 400
        assert_translated(response, code, params)

    def test_a_number_that_is_not_finite(
        self, authenticated_client, factory, path, assert_translated
    ):
        problem = make(factory, "python", "def f(n: float) -> float:")
        response = authenticated_client.post(
            f"/api/problems/{problem.slug}/{path}/",
            '{"input": {"n": 1e999}}',
            content_type="application/json",
        )
        assert response.status_code == 400
        assert_translated(response, ErrorCode.INPUT_NOT_FINITE, {"name": "n"})

    @pytest.mark.parametrize(
        "language, hint, value, code",
        [
            ("java", "int", 2**31, ErrorCode.INT_OUT_OF_RANGE),
            ("c", "int", 2**31, ErrorCode.INT_OUT_OF_RANGE),
            ("java", "list[int]", [1, 2**31], ErrorCode.INT_OUT_OF_RANGE),
            ("c", "float", 2**53 + 1, ErrorCode.FLOAT_NOT_EXACT),
            ("c", "str", "a\0b", ErrorCode.NUL_IN_STRING),
            ("c", "list[str]", ["a", "\0"], ErrorCode.NUL_IN_STRING),
            ("c", "str", "\ud800", ErrorCode.INVALID_CHARACTER),
        ],
    )
    def test_values_the_language_cannot_hold(
        self,
        authenticated_client,
        factory,
        path,
        language,
        hint,
        value,
        code,
        assert_translated,
    ):
        problem = make(factory, language, f"def f(n: {hint}) -> int:")
        response = post(authenticated_client, path, problem.slug, {"n": value})
        assert response.status_code == 400
        assert_translated(response, code, {"name": "n"})

    @pytest.mark.parametrize(
        "language, hint, shown",
        [
            ("python", "list[int]", "list[int]"),
            ("python", "dict[str, int]", "dict[str, int]"),
            ("java", "list[str]", "String[]"),
            ("java", "bool", "boolean"),
            ("c", "list[float]", "double[]"),
            ("c", "bool", "bool"),
        ],
    )
    def test_the_expected_type_is_the_languages(
        self,
        authenticated_client,
        factory,
        path,
        language,
        hint,
        shown,
        assert_translated,
    ):
        problem = make(factory, language, f"def f(n: {hint}) -> int:")
        response = post(authenticated_client, path, problem.slug, {"n": 7})
        assert response.status_code == 400
        assert_translated(response, ErrorCode.WRONG_TYPE, {"name": "n", "type": shown})

    @LANGUAGES
    @pytest.mark.parametrize(
        "error_type, suffix",
        [
            ("Timeout", "timeout"),
            ("MemoryError", "memory"),
            ("Busy", "busy"),
            ("SandboxError", "unavailable"),
            ("CompileError", "broken"),
            ("FunctionNotFound", "broken"),
            ("ZeroDivisionError", "error"),
            ("InputTooLarge", None),
            ("SerializationError", None),
        ],
    )
    def test_oracle_failures(
        self,
        authenticated_client,
        factory,
        path,
        language,
        error_type,
        suffix,
        assert_translated,
    ):
        problem = make(factory, language, INT_SIGNATURE)
        outcome = {"ok": False, "error_type": error_type, "error": "SECRET = 42"}
        with patch(ORACLE_CALL, return_value=outcome):
            response = post(authenticated_client, path, problem.slug, {"n": 1})
        assert response.status_code == 200
        assert response.data["success"] is False
        subject = "client" if path == "probe" else "function"
        code = (
            f"{subject}_{suffix}"
            if suffix
            else {
                "InputTooLarge": ErrorCode.INPUT_TOO_LARGE,
                "SerializationError": ErrorCode.RESULT_UNUSABLE,
            }[error_type]
        )
        params = {"detail": "SECRET = 42"} if suffix == "error" else {}
        assert_translated(response, code, params)
        if error_type == "CompileError":
            # The compiler's text quotes the reference solution.
            assert "SECRET" not in json.dumps(response.data)

    def test_rate_limit(self, authenticated_client, factory, path, assert_translated):
        problem = make(factory, "python", INT_SIGNATURE)
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = post(authenticated_client, path, problem.slug, {"n": 1})
        assert response.status_code == 429
        assert_translated(response, ErrorCode.RATE_LIMITED, {})


@pytest.mark.parametrize(
    "factory", [ProbeableCodeProblemFactory, ProbeableSpecProblemFactory]
)
def test_names_the_type_whatever_the_problem_stored(
    authenticated_client, factory, assert_translated
):
    problem = factory(
        is_active=True,
        function_signature=INT_SIGNATURE,
        show_function_signature=False,
    )
    response = post(authenticated_client, "probe", problem.slug, {"n": "abc"})
    assert response.data["error"] == "Parameter 'n' must be an int"
    assert_translated(response, ErrorCode.WRONG_TYPE, {"name": "n", "type": "int"})


def test_an_answer_has_no_code(authenticated_client):
    problem = make(ProbeableCodeProblemFactory, "java", INT_SIGNATURE)
    with (
        patch(ORACLE_CALL, return_value={"ok": True, "result": 3}),
        patch.object(ProbeService, "_record_probe"),
    ):
        response = post(authenticated_client, "probe", problem.slug, {"n": 1})
    assert response.data["result"] == 3
    assert "code" not in response.data


def test_no_questions_left(authenticated_client, assert_translated):
    problem = make(ProbeableCodeProblemFactory, "python", INT_SIGNATURE)
    with patch.object(ProbeService, "_take_probe", return_value=False):
        response = post(authenticated_client, "probe", problem.slug, {"n": 1})
    assert response.data["success"] is False
    assert_translated(response, ErrorCode.NO_PROBES_LEFT, {})


def test_demo_refusals_keep_the_codes_the_embed_translates():
    """requestError.ts maps these two to the embed's own messages."""
    assert demo_limits.DemoLimitReached.code == "demo_limit_reached"
    assert demo_limits.DemoUnavailable.code == "demo_unavailable"
