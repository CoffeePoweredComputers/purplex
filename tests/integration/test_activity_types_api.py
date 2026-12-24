"""GET /api/activity-types/: the payload the editor reads, pinned per type.

``snapshots/activity_types/<type>.json`` holds each type's whole entry. A
deliberate change to a declaration changes its file in the same commit.
"""

import json
from pathlib import Path

import pytest
from django.urls import reverse
from rest_framework import status

from purplex.problems_app.handlers import get_registered_types

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

SNAPSHOTS = Path(__file__).parent / "snapshots" / "activity_types"
URL = reverse("activity_types")


def test_every_type_has_a_snapshot_and_no_other():
    assert {path.stem for path in SNAPSHOTS.glob("*.json")} == set(
        get_registered_types()
    )


@pytest.mark.parametrize("problem_type", sorted(get_registered_types()))
def test_payload_matches_the_snapshot(authenticated_client, problem_type):
    response = authenticated_client.get(URL)
    served = {entry["type"]: entry for entry in response.json()["types"]}
    path = SNAPSHOTS / f"{problem_type}.json"

    assert served[problem_type] == json.loads(path.read_text()), (
        f"{problem_type}: the served entry changed. If that is intended, put this "
        f"in {path}:\n{json.dumps(served[problem_type], indent=2)}"
    )


def test_response_keeps_its_shape(authenticated_client):
    response = authenticated_client.get(URL)

    assert response.status_code == status.HTTP_200_OK
    assert set(response.json()) == {"types", "default"}
    assert response.json()["default"] == "eipl"
    for entry in response.json()["types"]:
        assert set(entry) == {
            "type",
            "label",
            "has_pipeline",
            "admin_config",
            "authoring",
        }


def test_requires_authentication(api_client):
    assert api_client.get(URL).status_code in (
        status.HTTP_401_UNAUTHORIZED,
        status.HTTP_403_FORBIDDEN,
    )
