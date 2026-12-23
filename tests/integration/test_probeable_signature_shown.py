"""Probeable students always see the signature, in every language.

``show_function_signature`` used to hide the types. The option is retired:
problems that stored it show the signature, and saving it changes nothing.
"""

import pytest
from rest_framework.test import APIClient

from purplex.problems_app.handlers import get_handler
from tests.embed_helpers import embed_client, visitor
from tests.factories import (
    EmbedFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetMembershipFactory,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.django_db,
    pytest.mark.parametrize(
        "factory",
        [ProbeableCodeProblemFactory, ProbeableSpecProblemFactory],
        ids=["probeable_code", "probeable_spec"],
    ),
]

SIGNATURE = "def f(xs: list[int], label: str) -> bool"
PARAMETERS = [{"name": "xs", "type": "list[int]"}, {"name": "label", "type": "str"}]


@pytest.fixture(params=["python", "java", "c"])
def language(request, settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]
    return request.param


@pytest.fixture
def problem(factory, language):
    """A problem that stored the retired "hidden" setting."""
    return factory(
        programming_language=language,
        function_signature=SIGNATURE,
        function_name="f",
        show_function_signature=False,
        is_active=True,
    )


class TestStudentPayloads:
    @staticmethod
    def _assert_signature_shown(payload):
        assert payload["function_signature"] == SIGNATURE
        assert payload["display_config"]["show_function_signature"] is True
        assert payload["probe_config"]["function_signature"] == SIGNATURE
        assert payload["probe_config"]["parameters"] == PARAMETERS

    def test_problem_set(self, authenticated_client, problem):
        problem_set = ProblemSetMembershipFactory(problem=problem).problem_set
        response = authenticated_client.get(f"/api/problem-sets/{problem_set.slug}/")
        assert response.status_code == 200
        (payload,) = response.json()["problems"]
        self._assert_signature_shown(payload)

    def test_problem_detail(self, authenticated_client, problem):
        ProblemSetMembershipFactory(problem=problem)
        response = authenticated_client.get(f"/api/problems/{problem.slug}/")
        assert response.status_code == 200
        assert response.json()["function_signature"] == SIGNATURE

    def test_embed(self, settings, problem):
        settings.DEMO_EMBED_ENABLED = True
        _, token = visitor(EmbedFactory(problem=problem))
        response = embed_client(token).get("/api/embed/problem/")
        assert response.status_code == 200
        self._assert_signature_shown(response.json())

    def test_probe_status(self, authenticated_client, problem):
        response = authenticated_client.get(
            f"/api/problems/{problem.slug}/probe/status/"
        )
        assert response.status_code == 200
        assert response.json()["function_signature"] == SIGNATURE
        assert response.json()["parameters"] == PARAMETERS

    def test_a_refused_probe_names_the_type(self, authenticated_client, problem):
        response = authenticated_client.post(
            f"/api/problems/{problem.slug}/probe/",
            {"input": {"xs": 5, "label": "a"}},
            format="json",
        )
        assert response.status_code == 400
        python = problem.programming_language == "python"
        kind = "a list of int" if python else "an array of int"
        assert response.json()["error"] == f"Parameter 'xs' must be {kind}"


class TestOracleErrors:
    def test_the_exception_text_is_shown_and_the_source_is_not(
        self, authenticated_client, factory
    ):
        problem = factory(
            function_signature=SIGNATURE,
            function_name="f",
            reference_solution=(
                "def f(xs, label):\n    zq_marker = label\n    return xs[5]"
            ),
            show_function_signature=False,
            is_active=True,
        )
        response = authenticated_client.post(
            f"/api/problems/{problem.slug}/probe/",
            {"input": {"xs": [1], "label": "a"}},
            format="json",
        )
        assert response.status_code == 200
        assert response.json()["success"] is False
        assert response.json()["error"] == "list index out of range"
        assert "zq_marker" not in response.content.decode()


class TestSavingTheRetiredKey:
    """Older clients and imports still send the key: accepted and ignored."""

    @pytest.mark.parametrize("sent", [True, False, "nonsense"])
    def test_create_and_update(self, admin_client: APIClient, factory, sent):
        problem_type = factory._meta.model().polymorphic_type
        data = {
            "title": "Old client",
            "problem_type": problem_type,
            "reference_solution": "def f(xs, label):\n    return True",
            "function_signature": SIGNATURE,
            "function_name": "f",
            "show_function_signature": sent,
        }
        created = admin_client.post("/api/admin/problems/", data, format="json")
        assert created.status_code == 201, created.data
        url = f"/api/admin/problems/{created.data['slug']}/"
        updated = admin_client.put(url, data, format="json")
        assert updated.status_code == 200, updated.data
        assert "show_function_signature" not in admin_client.get(url).data

    def test_the_editor_is_not_offered_the_option(self, factory):
        handler = get_handler(factory._meta.model().polymorphic_type)
        fields = handler.get_admin_config()["optional_fields"]
        assert "show_function_signature" not in fields
