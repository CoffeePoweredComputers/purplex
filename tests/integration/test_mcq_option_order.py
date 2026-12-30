"""Shuffled MCQ options: one order per student and problem, on every page load."""

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from tests.embed_helpers import embed_client, visitor
from tests.factories import (
    EmbedFactory,
    McqProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    UserFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


@pytest.fixture
def problem():
    return McqProblemFactory(
        shuffle_options=True,
        options=[
            {"id": letter, "text": f"Option {letter}", "is_correct": letter == "a"}
            for letter in "abcdef"
        ],
    )


def order(payload) -> list[str]:
    """The option order of a problem payload; both places it is sent agree."""
    ids = [option["id"] for option in payload["options"]]
    assert [option["id"] for option in payload["input_config"]["options"]] == ids
    return ids


def test_student_page_keeps_the_order(problem):
    problem_set = ProblemSetFactory(is_public=True)
    ProblemSetMembershipFactory(problem_set=problem_set, problem=problem)

    def orders_for(student):
        client = APIClient()
        client.force_authenticate(student)
        url = reverse("problem_set_detail", args=[problem_set.slug])
        return [order(client.get(url).json()["problems"][0]) for _ in range(4)]

    first_orders = []
    for student in UserFactory.create_batch(8):
        loads = orders_for(student)
        assert all(load == loads[0] for load in loads)
        assert sorted(loads[0]) == list("abcdef")
        first_orders.append(tuple(loads[0]))
    assert len(set(first_orders)) > 1


def test_embed_keeps_the_order(settings, problem):
    settings.DEMO_EMBED_ENABLED = True
    embed = EmbedFactory(problem=problem)

    first_orders = set()
    for _ in range(8):
        _, token = visitor(embed)
        client = embed_client(token)
        loads = [order(client.get(reverse("embed_problem")).json()) for _ in range(4)]
        assert all(load == loads[0] for load in loads)
        first_orders.add(tuple(loads[0]))
    assert len(first_orders) > 1
