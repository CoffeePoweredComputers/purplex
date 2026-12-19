"""The pl-purplex element and Purplex together, without a browser: the
element's render() signs the launch, Purplex opens an identified session
with it and issues a score token for a graded submission, and the element's
grade() turns that token into the PrairieLearn score (and refuses it in
another variant)."""

import json
import re
from html import unescape

import pytest
from rest_framework.test import APIClient

from purplex.embed.services import token_service
from purplex.users_app.repositories import UserRepository
from tests.embed_helpers import embed_client, pl_key
from tests.factories import (
    PrairieLearnEmbedFactory,
    PrairieLearnSubmissionFactory,
    SubmissionFactory,
)
from tests.pl_element import element_data, load_element

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

SEED = 31337


@pytest.fixture
def embed(settings):
    settings.DEMO_EMBED_ENABLED = True
    settings.PRAIRIELEARN_EMBED_ENABLED = True
    return PrairieLearnEmbedFactory()


@pytest.fixture
def course_files(tmp_path, embed):
    key = pl_key(embed)
    (tmp_path / "purplex").mkdir()
    (tmp_path / "purplex" / "config.json").write_text(
        json.dumps(
            {
                "origin": "https://purplex.example.edu",
                "kid": key.key_id,
                "keys": {key.key_id: key.secret},
            }
        )
    )
    return tmp_path


def test_launch_from_render_to_score_in_grade(embed, course_files):
    element = load_element()
    html = f'<pl-purplex embed="{embed.public_id}" question="q1"></pl-purplex>'

    page = element.render(
        html, element_data(course_files, uid="ada@example.edu", variant_seed=SEED)
    )
    launch = unescape(re.search(r"data-launch='([^']*)'", page).group(1))

    session = APIClient().post(
        "/api/embed/session/",
        {"public_id": embed.public_id, "launch": launch},
        format="json",
    )
    assert session.status_code == 201, session.data
    token = session.data["token"]
    user = UserRepository.get_with_profile(int(token_service.decode(token)["sub"]))
    submission = SubmissionFactory(
        user=user,
        problem=embed.problem,
        problem_set=embed.problem_set,
        submission_type="debug_fix",
        execution_status="completed",
        score=75,
    )
    # Made in this launch, as the submit view records it.
    PrairieLearnSubmissionFactory(
        launch_id=token_service.decode(token)["scope"]["launch"],
        submission=submission,
    )
    issued = embed_client(token).post(
        "/api/embed/score/",
        {"submission_id": str(submission.submission_id)},
        format="json",
    )
    assert issued.status_code == 200, issued.data

    def grade(variant_seed):
        data = element_data(
            course_files, uid="ada@example.edu", variant_seed=variant_seed, panel=None
        )
        data["submitted_answers"]["purplex"] = issued.data["score_token"]
        element.parse(html, data)
        element.grade(html, data)
        return data["partial_scores"]["purplex"]

    assert grade(SEED)["score"] == 0.75
    assert grade(SEED + 1)["score"] == 0

    # The same launch cannot open a second session.
    again = APIClient().post(
        "/api/embed/session/",
        {"public_id": embed.public_id, "launch": launch},
        format="json",
    )
    assert again.status_code == 403
