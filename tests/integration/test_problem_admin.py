"""The Django admin pages of the problem types."""

import pytest
from django.contrib import admin
from django.test import Client
from django.urls import reverse

from purplex.problems_app.models import Problem
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    McqProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    PromptProblemFactory,
    RefuteProblemFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

FACTORIES = {
    "eipl": EiplProblemFactory,
    "mcq": McqProblemFactory,
    "prompt": PromptProblemFactory,
    "debug_fix": DebugFixProblemFactory,
    "probeable_code": ProbeableCodeProblemFactory,
    "probeable_spec": ProbeableSpecProblemFactory,
    "refute": RefuteProblemFactory,
}


@pytest.fixture
def admin_client():
    user = UserProfileFactory(user__is_staff=True, user__is_superuser=True).user
    client = Client()
    client.force_login(user)
    return client


def test_problem_list_shows_every_type(admin_client):
    problems = [factory() for factory in FACTORIES.values()]

    response = admin_client.get(reverse("admin:problems_app_problem_changelist"))

    assert response.status_code == 200
    page = response.content.decode()
    for problem in problems:
        assert problem.slug in page


def test_every_type_of_the_problem_list_has_an_admin():
    """A type added to the list without its own admin breaks the whole list."""
    problem_admin = admin.site._registry[Problem]
    assert set(problem_admin.child_models) <= set(admin.site._registry)


@pytest.mark.parametrize("problem_type", FACTORIES)
def test_change_pages_of_each_type(admin_client, problem_type):
    problem = FACTORIES[problem_type]()
    model_name = problem._meta.model_name

    for url in (
        reverse("admin:problems_app_problem_change", args=[problem.pk]),
        reverse(f"admin:problems_app_{model_name}_change", args=[problem.pk]),
        reverse(f"admin:problems_app_{model_name}_changelist"),
    ):
        response = admin_client.get(url)
        assert response.status_code == 200, url
        assert problem.title in response.content.decode(), url


def test_problem_lookup_popup_and_search(admin_client):
    """The magnifying glass beside "Problem" on other forms (the embed form)."""
    wanted = DebugFixProblemFactory(title="Count the vowels")
    other = McqProblemFactory(title="Loop bounds")

    response = admin_client.get(
        reverse("admin:problems_app_problem_changelist"),
        {"_to_field": "id", "_popup": "1", "q": "vowels"},
    )

    assert response.status_code == 200
    page = response.content.decode()
    assert wanted.slug in page
    assert other.slug not in page


def test_problem_autocomplete(admin_client):
    """The problem picker of the problem set form."""
    problem = RefuteProblemFactory(title="Always positive")

    response = admin_client.get(
        reverse("admin:autocomplete"),
        {
            "app_label": "problems_app",
            "model_name": "problemsetmembership",
            "field_name": "problem",
            "term": "positive",
        },
    )

    assert response.status_code == 200
    assert [row["id"] for row in response.json()["results"]] == [str(problem.pk)]


def test_claim_predicate_cannot_be_edited_in_the_admin(admin_client):
    """It is a Python expression the server evaluates; only the API checks it."""
    problem = RefuteProblemFactory()
    page = admin_client.get(
        reverse("admin:problems_app_refuteproblem_change", args=[problem.pk])
    )
    assert page.status_code == 200
    html = page.content.decode()
    assert 'name="claim_text"' in html
    assert 'name="claim_predicate"' not in html


def test_bug_hints_are_not_in_what_students_are_sent():
    """The hint texts name the bug, and the handler config goes to students."""
    import json

    from purplex.problems_app.handlers import get_handler

    problem = DebugFixProblemFactory(
        bug_hints=[{"level": 1, "text": "SECRET the loop starts at one"}]
    )
    config = get_handler("debug_fix").get_problem_config(problem)
    assert "SECRET" not in json.dumps(config)
