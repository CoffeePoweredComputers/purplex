"""GET /api/last-submission/<slug>/ shows a Refute submission's outcome again."""

import json
from unittest.mock import patch

import pytest

from tests.factories import (
    EiplProblemFactory,
    ProblemSetMembershipFactory,
    RefuteProblemFactory,
    SubmissionFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

ORACLE_CALL = "purplex.problems_app.services.oracle_service.OracleService.call"
# Too long to turn up in the submission's random id; still a 32-bit int.
COUNTEREXAMPLE = -1987654321
LANGUAGES = pytest.mark.parametrize("language", ["python", "java", "c"])


class FakeRedis(dict):
    """The two commands the Refute outcome cache uses."""

    def set(self, key, value, ex):
        self[key] = value


@pytest.fixture(autouse=True)
def outcome_cache(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]
    with (
        patch(
            "purplex.problems_app.handlers.refute.outcome_cache.get_rate_limit_client",
            return_value=FakeRedis(),
        ),
        patch(
            "purplex.problems_app.services.oracle_service.OracleService.compile_error",
            return_value=None,
        ),
    ):
        yield


@pytest.fixture
def oracle():
    with patch(ORACLE_CALL, return_value={"ok": True, "result": -6}) as call:
        yield call


def refute(language):
    flags = {} if language == "python" else {language: True}
    return RefuteProblemFactory(
        is_active=True,
        function_signature="def f(x: int) -> int:",
        claim_text="f is always positive",
        claim_predicate="result > 0",
        expected_counterexample={"x": COUNTEREXAMPLE},
        **flags,
    )


def last(client, problem):
    response = client.get(f"/api/last-submission/{problem.slug}/")
    assert response.status_code == 200, response.data
    return response.data


def stored(user, problem, **kwargs):
    return SubmissionFactory(
        user=user,
        problem=problem,
        submission_type=problem.problem_type,
        **{
            "raw_input": '{"x": -3}',
            "is_correct": True,
            "passed_all_tests": True,
            "score": 100,
            "execution_status": "completed",
            **kwargs,
        },
    )


@LANGUAGES
def test_a_reload_shows_what_the_submission_said(
    authenticated_client, oracle, language
):
    problem = refute(language)
    membership = ProblemSetMembershipFactory(problem=problem)
    sent = authenticated_client.post(
        "/api/submit/",
        {
            "problem_slug": problem.slug,
            "problem_set_slug": membership.problem_set.slug,
            "raw_input": '{"x": -3}',
        },
        format="json",
    )
    assert sent.data["claim_disproven"] is True, sent.data

    shown = last(authenticated_client, problem)["refute_result"]
    assert oracle.call_count == 1
    for field in (
        "claim_disproven",
        "input_args",
        "result_value",
        "execution_success",
        "claim_text",
        "function_signature",
        "score",
    ):
        assert shown[field] == sent.data[field]
    # The author's stored counterexample is never shown.
    assert str(COUNTEREXAMPLE) not in json.dumps(shown)


def test_without_the_cache_the_function_runs_once(authenticated_client, user, oracle):
    problem = refute("java")
    stored(user, problem)
    first = last(authenticated_client, problem)["refute_result"]
    assert first["result_value"] == -6
    assert last(authenticated_client, problem)["refute_result"] == first
    assert oracle.call_count == 1


def test_over_the_rate_limit_the_function_does_not_run(
    authenticated_client, user, oracle
):
    problem = refute("python")
    stored(user, problem)
    with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
        data = last(authenticated_client, problem)
    assert data["user_prompt"] == '{"x": -3}'
    assert data["refute_result"] is None
    oracle.assert_not_called()


def submit(client, membership, raw_input):
    return client.post(
        "/api/submit/",
        {
            "problem_slug": membership.problem.slug,
            "problem_set_slug": membership.problem_set.slug,
            "raw_input": raw_input,
        },
        format="json",
    )


def test_an_ungraded_attempt_does_not_hide_the_graded_one(authenticated_client, oracle):
    problem = refute("python")
    membership = ProblemSetMembershipFactory(problem=problem)
    submit(authenticated_client, membership, '{"x": -3}')
    before = last(authenticated_client, problem)

    oracle.return_value = {"ok": False, "error_type": "Busy", "error": "busy"}
    response = submit(authenticated_client, membership, '{"x": -4}')
    assert "claim_disproven" not in response.data

    after = last(authenticated_client, problem)
    assert after == before
    assert after["refute_result"]["claim_disproven"] is True
    assert (after["user_prompt"], after["score"]) == ('{"x": -3}', 100)


@pytest.mark.parametrize(
    "outcome",
    [
        {"ok": False, "error_type": "Timeout", "error": "slow"},
        {"ok": False, "error_type": "ZeroDivisionError", "error": "by zero"},
        # Disagrees with the stored verdict: the claim holds
        {"ok": True, "result": 6},
    ],
    ids=["timeout", "raises", "disagrees"],
)
def test_a_run_that_shows_nothing_is_not_repeated(
    authenticated_client, user, oracle, outcome
):
    oracle.return_value = outcome
    problem = refute("python")
    stored(user, problem)
    for _ in range(3):
        assert last(authenticated_client, problem)["refute_result"] is None
    assert oracle.call_count == 1


@pytest.mark.parametrize("error_type", ["Busy", "SandboxError"])
def test_a_sandbox_failure_is_tried_again(
    authenticated_client, user, oracle, error_type
):
    answer = oracle.return_value
    oracle.return_value = {"ok": False, "error_type": error_type, "error": "x"}
    problem = refute("python")
    stored(user, problem)
    assert last(authenticated_client, problem)["refute_result"] is None
    oracle.return_value = answer
    shown = last(authenticated_client, problem)["refute_result"]
    assert shown["result_value"] == -6


def test_an_attempt_that_was_not_graded_has_no_outcome(
    authenticated_client, user, oracle
):
    problem = refute("python")
    stored(
        user,
        problem,
        execution_status="pending",
        is_correct=False,
        passed_all_tests=False,
        score=0,
    )
    assert last(authenticated_client, problem)["refute_result"] is None
    oracle.assert_not_called()


def test_other_types_have_no_refute_result(authenticated_client, user):
    problem = EiplProblemFactory(is_active=True)
    stored(user, problem, raw_input="doubles x")
    assert last(authenticated_client, problem)["refute_result"] is None


def test_a_failure_is_sent_with_its_code(authenticated_client, oracle):
    oracle.return_value = {
        "ok": False,
        "error_type": "ZeroDivisionError",
        "error": "division by zero",
    }
    problem = refute("python")
    membership = ProblemSetMembershipFactory(problem=problem)
    sent = authenticated_client.post(
        "/api/submit/",
        {
            "problem_slug": problem.slug,
            "problem_set_slug": membership.problem_set.slug,
            "raw_input": '{"x": 0}',
        },
        format="json",
    )
    assert sent.data["execution_success"] is False
    assert sent.data["execution_error"] == "division by zero"
    assert sent.data["execution_error_code"] == "function_error"
    assert sent.data["execution_error_params"] == {"detail": "division by zero"}
