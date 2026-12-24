"""Comprehension levels are saved for the types that are graded on them.

Grading reads the segmentation fields of EiPL and Probeable Spec problems, so
what the editor sends must be stored (#323), and saving a problem as it was
loaded must leave them as they were (#328). The editor's half is covered by
``segmentationRoundTrip.test.ts``.
"""

import pytest
from rest_framework.test import APIClient

from tests.factories import EiplProblemFactory, ProbeableSpecProblemFactory

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

FACTORIES = {
    "eipl": EiplProblemFactory,
    "probeable_spec": ProbeableSpecProblemFactory,
}
EXAMPLES = {
    "relational": {"prompt": "squares x", "segments": ["squares"], "code_lines": [[2]]},
    "multi_structural": {
        "prompt": "takes x, multiplies it",
        "segments": ["takes x", "multiplies"],
        "code_lines": [[1], [2]],
    },
}
LEVELS = [
    "segmentation_config",
    "segmentation_threshold",
    "requires_highlevel_comprehension",
]

each_type = pytest.mark.parametrize("problem_type", FACTORIES)
each_role = pytest.mark.parametrize("role", ["admin", "instructor"])


def client_for(role: str, admin_user, instructor) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=admin_user if role == "admin" else instructor)
    return client


def levels(problem) -> dict:
    problem.refresh_from_db()
    return {field: getattr(problem, field) for field in LEVELS}


@each_role
@each_type
def test_levels_are_stored_loaded_and_graded_on(
    problem_type, role, admin_user, instructor
):
    problem = FACTORIES[problem_type](
        created_by=instructor, requires_highlevel_comprehension=False
    )
    sent = {
        "segmentation_config": {"enabled": True, "examples": EXAMPLES},
        "segmentation_threshold": 4,
        "requires_highlevel_comprehension": True,
    }

    client = client_for(role, admin_user, instructor)
    url = f"/api/{role}/problems/{problem.slug}/"
    response = client.put(url, sent, format="json")

    assert response.status_code == 200, response.data
    loaded = client.get(url).data
    assert {field: loaded[field] for field in LEVELS} == sent
    assert loaded["segmentation_enabled"] is True
    assert levels(problem) == sent
    assert problem.segmentation_enabled is True
    assert problem.get_segmentation_threshold == 4


@each_role
@each_type
def test_levels_are_stored_on_create(problem_type, role, admin_user, instructor):
    client = client_for(role, admin_user, instructor)
    sent = {
        "segmentation_config": {"enabled": True, "examples": EXAMPLES},
        "segmentation_threshold": 1,
        "requires_highlevel_comprehension": True,
    }
    response = client.post(
        f"/api/{role}/problems/",
        {
            "title": "Levels",
            "problem_type": problem_type,
            "description": "What does f do with x?",
            "function_name": "f",
            "function_signature": "def f(x: int) -> int",
            "reference_solution": "def f(x):\n    return x",
            **sent,
        },
        format="json",
    )

    assert response.status_code == 201, response.data
    assert {field: response.data[field] for field in LEVELS} == sent


@each_role
@each_type
@pytest.mark.parametrize("required", [True, False])
@pytest.mark.parametrize(
    "config",
    [
        {},
        {"enabled": True, "examples": EXAMPLES},
        {"enabled": False, "examples": EXAMPLES},
    ],
    ids=["empty", "on", "off"],
)
def test_levels_survive_an_unchanged_save(
    config, required, problem_type, role, admin_user, instructor
):
    problem = FACTORIES[problem_type](
        created_by=instructor,
        segmentation_config=config,
        segmentation_threshold=5,
        requires_highlevel_comprehension=required,
    )
    before = levels(problem)

    client = client_for(role, admin_user, instructor)
    url = f"/api/{role}/problems/{problem.slug}/"
    loaded = client.get(url).data
    response = client.put(url, {f: loaded[f] for f in LEVELS}, format="json")

    assert response.status_code == 200, response.data
    assert levels(problem) == before


@each_type
def test_a_save_without_the_levels_leaves_them(problem_type, admin_user, instructor):
    problem = FACTORIES[problem_type](requires_highlevel_comprehension=False)
    before = levels(problem)

    client = client_for("admin", admin_user, instructor)
    url = f"/api/admin/problems/{problem.slug}/"
    response = client.put(url, {"title": "New title"}, format="json")

    assert response.status_code == 200, response.data
    assert levels(problem) == before


@each_type
def test_a_config_that_is_not_an_object_is_refused(
    problem_type, admin_user, instructor
):
    problem = FACTORIES[problem_type]()
    before = levels(problem)

    client = client_for("admin", admin_user, instructor)
    response = client.put(
        f"/api/admin/problems/{problem.slug}/",
        {"segmentation_config": [1], "requires_highlevel_comprehension": True},
        format="json",
    )

    assert response.status_code == 400
    assert "segmentation_config" in response.data
    assert levels(problem) == before
