"""Probes and Refute counterexamples in Java and C: API to real sandbox.

``tests/integration/test_probe_refute_compiled_languages.py`` covers what
surrounds the oracle, with ``OracleService.call`` patched. Here nothing is
patched: the request compiles the reference solution in a sandbox container
and runs it with the student's values. See test_java_sandbox.py for how these
tests are selected.
"""

import json

import pytest
from django.core.cache import cache

from purplex.problems_app.services import oracle_service
from purplex.submissions.models import Submission
from purplex.utils.redis_client import get_rate_limit_client
from tests.factories import (
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetMembershipFactory,
    RefuteProblemFactory,
)

pytestmark = [
    pytest.mark.docker_sandbox,
    pytest.mark.django_db,
    pytest.mark.usefixtures("docker_oracle"),
]

both_languages = pytest.mark.parametrize("language", ["java", "c"])

SUM_ABOVE = {
    "java": (
        "public static int sumAbove(int[] xs, int limit) {\n"
        "    int total = 0;\n"
        "    for (int x : xs) {\n        if (x > limit) total += x;\n    }\n"
        "    return total;\n}\n"
    ),
    "c": (
        "int sumAbove(const int* xs, int xs_len, int limit) {\n"
        "    int total = 0;\n"
        "    for (int i = 0; i < xs_len; i++) {\n"
        "        if (xs[i] > limit) total += xs[i];\n    }\n"
        "    return total;\n}\n"
    ),
}
# The first parameter is a text the function returns in brackets.
BRACKETED = {
    "java": (
        "public static String bracket(String text, boolean twice) {\n"
        '    String once = "[" + text + "]";\n'
        "    return twice ? once + once : once;\n}\n"
    ),
    "c": (
        "char* bracket(const char* text, bool twice) {\n"
        "    char* out = malloc(2 * strlen(text) + 5);\n"
        '    sprintf(out, "[%s]", text);\n'
        '    if (twice) sprintf(out, "[%s][%s]", text, text);\n'
        "    return out;\n}\n"
    ),
}
DIVIDES = {
    "java": "public static int f(int x) {\n    return 100 / x;\n}\n",
    "c": (
        "int f(int x) {\n    volatile int divisor = x;\n    return 100 / divisor;\n}\n"
    ),
}


@pytest.fixture(autouse=True)
def compiled_languages(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]
    cache.clear()


@pytest.fixture(autouse=True)
def redis_entries(monkeypatch):
    """Removes this test's probe history and compiled files from Redis."""
    client = get_rate_limit_client()
    kept = []
    store = oracle_service._store_archive

    def storing(key, archive):
        kept.append(key)
        store(key, archive)

    monkeypatch.setattr(oracle_service, "_store_archive", storing)
    yield kept
    if kept:
        client.delete(*kept)


@pytest.fixture
def student(authenticated_client, user):
    yield authenticated_client
    client = get_rate_limit_client()
    keys = list(client.scan_iter(f"probe:*:{user.id}"))
    if keys:
        client.delete(*keys)


def probe(client, problem, args):
    return client.post(
        f"/api/problems/{problem.slug}/probe/", {"input": args}, format="json"
    )


def history(client, problem):
    return client.get(f"/api/problems/{problem.slug}/probe/history/").data["history"]


def try_counterexample(client, problem, args):
    return client.post(
        f"/api/problems/{problem.slug}/test-counterexample/",
        {"input": args},
        format="json",
    )


def submit(client, problem, raw_input):
    membership = ProblemSetMembershipFactory(problem=problem)
    return client.post(
        "/api/submit/",
        {
            "problem_slug": problem.slug,
            "problem_set_slug": membership.problem_set.slug,
            "raw_input": raw_input,
        },
        format="json",
    )


def probeable(factory, language, name, signature, sources, **kwargs):
    return factory(
        **{language: True},
        is_active=True,
        function_name=name,
        function_signature=signature,
        reference_solution=sources[language],
        **kwargs,
    )


@both_languages
@pytest.mark.parametrize(
    "factory",
    [ProbeableCodeProblemFactory, ProbeableSpecProblemFactory],
    ids=["probeable_code", "probeable_spec"],
)
class TestProbe:
    def test_arrays_and_history(self, student, factory, language, redis_entries):
        problem = probeable(
            factory,
            language,
            "sumAbove",
            "def sumAbove(xs: list[int], limit: int) -> int",
            SUM_ABOVE,
        )
        asked = [
            ({"xs": [1, 9, 12], "limit": 5}, 21),
            ({"xs": [], "limit": 5}, 0),
            ({"xs": [2**31 - 1, -(2**31)], "limit": 0}, 2**31 - 1),
        ]
        for args, expected in asked:
            response = probe(student, problem, args)
            assert response.status_code == 200, response.data
            assert response.data["success"] is True, response.data
            assert response.data["result"] == expected
            assert response.data["error"] is None
        # Compiled once, however many inputs are tried.
        assert len(redis_entries) == 1
        assert [(e["input"], e["output"]) for e in history(student, problem)] == asked[
            ::-1
        ]

    @pytest.mark.parametrize(
        "text",
        ["plain", "", 'a"b\\n', "%s%d", '"; system("id"); //', "h\u00e9 \u4f60\n\t"],
    )
    def test_strings_come_back_unchanged(self, student, factory, language, text):
        problem = probeable(
            factory,
            language,
            "bracket",
            "def bracket(text: str, twice: bool) -> str",
            BRACKETED,
        )
        for twice, expected in ((False, f"[{text}]"), (True, f"[{text}][{text}]")):
            response = probe(student, problem, {"text": text, "twice": twice})
            assert response.data["success"] is True, response.data
            assert response.data["result"] == expected

    def test_failed_probe_is_free_and_says_why(self, student, factory, language):
        problem = probeable(factory, language, "f", "def f(x: int) -> int", DIVIDES)
        response = probe(student, problem, {"x": 0})
        assert response.status_code == 200
        assert response.data["success"] is False
        reason = {"java": "/ by zero", "c": "SIGFPE"}[language]
        assert reason in response.data["error"]
        assert history(student, problem) == []
        assert probe(student, problem, {"x": 7}).data["result"] == 14

    def test_hidden_signature_hides_the_crash(self, student, factory, language):
        problem = probeable(
            factory,
            language,
            "f",
            "def f(x: int) -> int",
            DIVIDES,
            show_function_signature=False,
        )
        assert probe(student, problem, {"x": 0}).data["error"] == (
            "These inputs could not be evaluated. Try different values."
        )

    def test_broken_reference_shows_no_source(self, student, factory, language):
        broken = {key: "SECRET_HELPER " + code for key, code in DIVIDES.items()}
        problem = probeable(factory, language, "f", "def f(x: int) -> int", broken)
        response = probe(student, problem, {"x": 1})
        assert response.data["success"] is False
        assert response.data["error"] == (
            "The oracle for this problem is not working. Please tell your instructor."
        )
        assert history(student, problem) == []


@both_languages
class TestProbeFloats:
    def test_large_float_from_a_browser(self, student, language):
        """JSON.stringify writes 2 ** 60 as 1152921504606847000."""
        code = {
            "java": "public static double f(double x) {\n    return x / 2;\n}\n",
            "c": "double f(double x) {\n    return x / 2;\n}\n",
        }
        problem = probeable(
            ProbeableCodeProblemFactory, language, "f", "def f(x: float) -> float", code
        )
        response = probe(student, problem, {"x": 1152921504606847000})
        assert response.data["result"] == 2.0**59


@both_languages
class TestRefute:
    def test_try_then_submit(self, student, language):
        problem = RefuteProblemFactory(**{language: True}, is_active=True)
        kept = try_counterexample(student, problem, {"x": 5})
        assert kept.data == {
            "success": True,
            "result": 10,
            "claim_disproven": False,
            "error": None,
        }
        tested = try_counterexample(student, problem, {"x": -5})
        assert (tested.data["result"], tested.data["claim_disproven"]) == (-10, True)

        response = submit(student, problem, '{"x": -5}')
        assert response.status_code == 200, response.data
        assert response.data["claim_disproven"] is True
        assert response.data["result_value"] == -10
        assert response.data["score"] == 100
        submission = Submission.objects.get()
        assert submission.passed_all_tests is True
        assert submission.programming_language == language

    def test_input_that_supports_the_claim_scores_zero(self, student, language):
        problem = RefuteProblemFactory(**{language: True}, is_active=True)
        response = submit(student, problem, '{"x": 5}')
        assert response.data["claim_disproven"] is False
        assert response.data["score"] == 0

    def test_predicate_reads_arrays_and_booleans_as_python_values(
        self, student, language
    ):
        code = {
            "java": (
                "public static boolean allSmall(int[] xs) {\n"
                "    for (int x : xs) if (x > 9) return false;\n"
                "    return true;\n}\n"
            ),
            "c": (
                "bool allSmall(const int* xs, int xs_len) {\n"
                "    for (int i = 0; i < xs_len; i++) if (xs[i] > 9) return false;\n"
                "    return true;\n}\n"
            ),
        }[language]
        problem = RefuteProblemFactory(
            **{language: True},
            is_active=True,
            function_signature="def allSmall(xs: list[int]) -> bool",
            reference_solution=code,
            claim_text="allSmall is true for every array with more than one item",
            claim_predicate="result is True or len(xs) < 2",
            expected_counterexample={"xs": [1, 10]},
        )
        for xs, disproven in (([1, 2], False), ([10], False), ([1, 10], True)):
            tested = try_counterexample(student, problem, {"xs": xs})
            submitted = submit(student, problem, json.dumps({"xs": xs}))
            assert tested.data["claim_disproven"] is disproven, tested.data
            assert submitted.data["claim_disproven"] is disproven

    def test_crash_is_a_graded_miss(self, student, language):
        problem = RefuteProblemFactory(
            **{language: True}, is_active=True, reference_solution=DIVIDES[language]
        )
        response = submit(student, problem, '{"x": 0}')
        assert response.data["execution_success"] is False
        assert {"java": "/ by zero", "c": "SIGFPE"}[language] in (
            response.data["execution_error"]
        )
        assert response.data["score"] == 0

    def test_broken_reference_is_not_graded_and_shows_no_source(
        self, student, language
    ):
        problem = RefuteProblemFactory(
            **{language: True},
            is_active=True,
            reference_solution="SECRET_HELPER " + DIVIDES[language],
        )
        tested = try_counterexample(student, problem, {"x": -5})
        submitted = submit(student, problem, '{"x": -5}')
        assert tested.data["error"] == (
            "The function for this problem is not working. Please tell your instructor."
        )
        assert "SECRET_HELPER" not in str(tested.data) + str(submitted.data)
        assert "score" not in submitted.data
        assert Submission.objects.get().execution_status == "pending"
