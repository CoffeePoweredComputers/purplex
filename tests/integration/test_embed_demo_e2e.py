"""A demo visit end to end in eager mode: session, consent, submit, graded row.

Celery runs eagerly (as in E2E), the LLM is the dev mock and the sandbox a
fake that grades on the host like the real service. One non-AI type
(Debug-fix) and one AI type (EiPL).
"""

from unittest.mock import MagicMock, patch

import pytest
from rest_framework.test import APIClient

from purplex.problems_app.services import test_grading
from purplex.problems_app.services.segmentation_service import SegmentationService
from purplex.submissions.models import Submission
from purplex.users_app.models import AccountKind
from tests.embed_helpers import embed_client
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    EmbedFactory,
    TestCaseFactory,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.django_db,
    pytest.mark.usefixtures("demo_counters"),
]

PIPELINE = "purplex.problems_app.tasks.pipeline"


def passing_sandbox():
    """Every run returns the expected outputs, graded on the host."""

    def test_solution(code, function_name, test_cases, **kwargs):
        records = {
            i: {"value": tc["expected_output"]} for i, tc in enumerate(test_cases)
        }
        return test_grading.grade(test_cases, records, function_name)

    service = MagicMock()
    service.test_solution.side_effect = test_solution
    return service


@pytest.fixture
def eager_demo(settings):
    settings.DEMO_EMBED_ENABLED = True
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.USE_MOCK_OPENAI = True
    sandbox = passing_sandbox()
    with (
        patch(
            "purplex.embed.services.session_service.demo_queue_is_healthy",
            return_value=True,
        ),
        patch(f"{PIPELINE}.SharedDockerServiceContext") as context,
        patch(f"{PIPELINE}.publish_progress"),
        patch(f"{PIPELINE}.publish_completion"),
        patch.object(SegmentationService, "_log_segmentation_debug"),
        patch.object(SegmentationService, "_log_segmentation_result"),
    ):
        context.return_value.__enter__.return_value = sandbox
        yield sandbox


def start_visit(embed):
    response = APIClient().post(
        "/api/embed/session/", {"public_id": embed.public_id}, format="json"
    )
    assert response.status_code == 201, response.data
    return embed_client(response.data["token"])


def test_debug_fix_demo_submission(eager_demo):
    problem = DebugFixProblemFactory(is_active=True)
    TestCaseFactory(problem=problem, inputs=[1, 2], expected_output=3)
    embed = EmbedFactory(problem=problem)
    client = start_visit(embed)

    detail = client.get(f"/api/problems/{problem.slug}/")
    assert detail.status_code == 200
    response = client.post(
        "/api/submit/",
        {"problem_slug": problem.slug, "raw_input": problem.reference_solution},
        format="json",
    )

    assert response.status_code == 202, response.data
    submission = Submission.objects.get()
    assert submission.user.profile.account_kind == AccountKind.DEMO
    assert submission.problem_set == embed.problem_set
    assert submission.course is None
    assert submission.score == 100
    assert submission.celery_task_id == response.data["request_id"]
    assert eager_demo.test_solution.call_count == 1

    last = client.get(f"/api/last-submission/{problem.slug}/")
    assert last.status_code == 200


def test_eipl_demo_submission_with_mock_llm(eager_demo):
    problem = EiplProblemFactory(is_active=True)
    TestCaseFactory(problem=problem, inputs=[2], expected_output=4)
    embed = EmbedFactory(problem=problem)
    client = start_visit(embed)

    # The notice's Start button records AI-processing consent first.
    assert client.post("/api/embed/consent/").status_code == 201
    response = client.post(
        "/api/submit/",
        {
            "problem_slug": problem.slug,
            "raw_input": "It returns twice the number it is given.",
        },
        format="json",
    )

    assert response.status_code == 202, response.data
    submission = Submission.objects.get()
    assert submission.user.profile.account_kind == AccountKind.DEMO
    assert submission.score == 100
    assert submission.code_variations.count() == 5
    assert eager_demo.test_solution.call_count == 5
