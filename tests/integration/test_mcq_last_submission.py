"""GET /api/last-submission/<slug>/ shows an MCQ submission's result again."""

import json

import pytest

from tests.factories import (
    McqProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    SubmissionFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

OPTIONS = [
    {"id": "a", "text": "Alpha", "is_correct": True, "explanation": "BECAUSE-A"},
    {"id": "b", "text": "Beta", "is_correct": False, "explanation": "BECAUSE-B"},
    {"id": "c", "text": "Gamma", "is_correct": True, "explanation": "BECAUSE-C"},
]
# What the client's MCQ panel reads of a submit response
PANEL_FIELDS = {
    "is_correct",
    "score",
    "submission_id",
    "completion_status",
    "selected_option",
    "selected_options",
}
ANSWER_FIELDS = {"correct_option", "correct_options"}


def in_set(*, reveal):
    problem = McqProblemFactory(is_active=True, options=OPTIONS, allow_multiple=True)
    return ProblemSetMembershipFactory(
        problem=problem, problem_set=ProblemSetFactory(reveal_mcq_answers=reveal)
    )


def submit(client, membership, raw_input):
    response = client.post(
        "/api/submit/",
        {
            "problem_slug": membership.problem.slug,
            "problem_set_slug": membership.problem_set.slug,
            "raw_input": raw_input,
        },
        format="json",
    )
    assert response.status_code == 200, response.data
    return response.data


def last(client, membership, *, in_its_set=True):
    params = {"problem_set_slug": membership.problem_set.slug} if in_its_set else {}
    response = client.get(f"/api/last-submission/{membership.problem.slug}/", params)
    assert response.status_code == 200, response.data
    return response.data


@pytest.mark.parametrize("answer", ['["a"]', '["a", "c"]', '["b"]'])
def test_a_reload_shows_what_the_submission_said(authenticated_client, answer):
    membership = in_set(reveal=True)
    sent = submit(authenticated_client, membership, answer)
    shown = last(authenticated_client, membership)["mcq_result"]
    assert set(shown) == PANEL_FIELDS | ANSWER_FIELDS
    assert shown == {field: sent[field] for field in shown}


@pytest.mark.parametrize("in_its_set", [True, False])
@pytest.mark.parametrize("answer", ['["a"]', '["b"]'])
def test_a_withheld_answer_stays_withheld(authenticated_client, answer, in_its_set):
    membership = in_set(reveal=False)
    sent = submit(authenticated_client, membership, answer)
    data = last(authenticated_client, membership, in_its_set=in_its_set)
    shown = data["mcq_result"]
    assert set(shown) == PANEL_FIELDS
    assert shown == {field: sent[field] for field in shown}
    # Not even that part of the selection was right
    assert (shown["score"], shown["completion_status"]) == (0, "incomplete")
    text = json.dumps(data, default=str)
    assert "Gamma" not in text
    assert "BECAUSE" not in text


def test_an_ungraded_attempt_does_not_hide_the_graded_one(authenticated_client, user):
    membership = in_set(reveal=True)
    submit(authenticated_client, membership, '["b"]')
    before = last(authenticated_client, membership)
    SubmissionFactory(
        user=user,
        problem=membership.problem,
        problem_set=membership.problem_set,
        submission_type="mcq",
        raw_input='["a"]',
        execution_status="pending",
    )
    assert last(authenticated_client, membership) == before


def test_only_an_ungraded_attempt_shows_no_result(authenticated_client, user):
    membership = in_set(reveal=True)
    SubmissionFactory(
        user=user,
        problem=membership.problem,
        problem_set=membership.problem_set,
        submission_type="mcq",
        raw_input='["a"]',
        execution_status="pending",
    )
    data = last(authenticated_client, membership)
    assert (data["user_prompt"], data["mcq_result"]) == ('["a"]', None)
