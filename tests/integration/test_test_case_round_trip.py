"""Saving a problem as it was loaded leaves its test cases as they were (#322).

These tests do over the API what the problem editor does: read the problem,
send its test cases back. That the editor's payload has every field is covered
by ``testCaseRoundTrip.test.ts``, and both together, in a browser, by
``e2e/instructor/test-case-round-trip.spec.ts``.
"""

import pytest
from rest_framework.test import APIClient

from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    McqProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    PromptProblemFactory,
    RefuteProblemFactory,
    TestCaseFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

# Per type: the factory, and the inputs and output of a test that fits its
# signature.
TYPES_WITH_TESTS = {
    "eipl": (EiplProblemFactory, [3], 6),
    "prompt": (PromptProblemFactory, [], "result"),
    "debug_fix": (DebugFixProblemFactory, [1, 2], 3),
    "probeable_code": (ProbeableCodeProblemFactory, [3], 6),
    "probeable_spec": (ProbeableSpecProblemFactory, [3], 9),
}
# What the editor sends back next to the type's own settings.
SENT_FIELDS = [
    "title",
    "problem_type",
    "programming_language",
    "function_name",
    "function_signature",
    "reference_solution",
    "test_cases",
]
# (description, is_hidden, is_sample)
TESTS = [
    ("plain", False, False),
    ("hidden", True, False),
    ("sample", False, True),
    ("", True, True),
]


@pytest.fixture(autouse=True)
def all_languages_enabled(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]


def language_traits(language: str) -> dict:
    return {} if language == "python" else {language: True}


def client_for(role: str, admin_user, instructor) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=admin_user if role == "admin" else instructor)
    return client


def stored_tests(problem) -> list[dict]:
    """Every field of the stored tests but the row's own id and creation time."""
    return list(
        problem.test_cases.order_by("order", "id").values(
            "inputs",
            "expected_output",
            "description",
            "is_hidden",
            "is_sample",
            "order",
        )
    )


@pytest.mark.parametrize("role", ["admin", "instructor"])
@pytest.mark.parametrize("language", ["python", "java", "c"])
@pytest.mark.parametrize("problem_type", TYPES_WITH_TESTS)
def test_test_cases_survive_an_unchanged_save(
    problem_type, language, role, admin_user, instructor
):
    factory, inputs, expected_output = TYPES_WITH_TESTS[problem_type]
    problem = factory(created_by=instructor, **language_traits(language))
    for order, (description, is_hidden, is_sample) in enumerate(TESTS):
        TestCaseFactory(
            problem=problem,
            inputs=inputs,
            expected_output=expected_output,
            description=description,
            is_hidden=is_hidden,
            is_sample=is_sample,
            order=order,
        )
    before = stored_tests(problem)
    assert len(before) == len(TESTS)

    client = client_for(role, admin_user, instructor)
    url = f"/api/{role}/problems/{problem.slug}/"
    loaded = client.get(url).data
    response = client.put(url, {f: loaded[f] for f in SENT_FIELDS}, format="json")

    assert response.status_code == 200, response.data
    assert stored_tests(problem) == before


@pytest.mark.parametrize("role", ["admin", "instructor"])
@pytest.mark.parametrize("language", ["python", "java", "c"])
def test_refute_counterexample_survives_an_unchanged_save(
    language, role, admin_user, instructor
):
    problem = RefuteProblemFactory(created_by=instructor, **language_traits(language))
    fields = ["claim_text", "claim_predicate", "expected_counterexample"]
    before = {field: getattr(problem, field) for field in fields}

    client = client_for(role, admin_user, instructor)
    url = f"/api/{role}/problems/{problem.slug}/"
    loaded = client.get(url).data
    response = client.put(url, {f: loaded[f] for f in fields}, format="json")

    assert response.status_code == 200, response.data
    problem.refresh_from_db()
    assert {field: getattr(problem, field) for field in fields} == before


@pytest.mark.parametrize("role", ["admin", "instructor"])
def test_mcq_options_survive_an_unchanged_save(role, admin_user, instructor):
    options = [
        {"id": "a", "text": "A", "is_correct": True, "explanation": "Yes"},
        {"id": "b", "text": "B", "is_correct": True, "explanation": ""},
        {"id": "c", "text": "C", "is_correct": False, "explanation": "No"},
    ]
    problem = McqProblemFactory(
        created_by=instructor, allow_multiple=True, options=options
    )

    client = client_for(role, admin_user, instructor)
    url = f"/api/{role}/problems/{problem.slug}/"
    loaded = client.get(url).data
    response = client.put(url, {"options": loaded["options"]}, format="json")

    assert response.status_code == 200, response.data
    problem.refresh_from_db()
    assert problem.options == options
    assert problem.allow_multiple is True
