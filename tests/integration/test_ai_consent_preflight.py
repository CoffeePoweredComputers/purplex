"""Every AI-graded type checks AI-processing consent before the row exists (#141).

EiPL and Probeable Spec already declared it; Prompt did not, so a Prompt
submission without consent created a Submission row and then failed inside
the pipeline (generate_variations_helper), leaving an orphan row. Now all
three answer a clean 403 ``consent_required`` with no row and nothing queued.
"""

from unittest.mock import MagicMock, patch

import pytest
from rest_framework.test import APIClient

from purplex.embed.services import demo_limits
from purplex.problems_app.handlers import get_handler
from purplex.submissions.models import Submission
from purplex.users_app.models import ConsentType
from tests.embed_helpers import embed_client, visitor
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    EmbedFactory,
    McqProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetMembershipFactory,
    PromptProblemFactory,
    UserConsentFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

DESCRIPTION = "It doubles the number it is given and returns the result."
AI_TYPES = [
    ("eipl", EiplProblemFactory),
    ("prompt", PromptProblemFactory),
    ("probeable_spec", ProbeableSpecProblemFactory),
]


@pytest.fixture
def enqueue_spies():
    """Every async handler's enqueue, recorded instead of queued."""
    spies = {}
    patches = []
    for name in ("eipl", "prompt", "probeable_spec", "debug_fix", "probeable_code"):
        spy = MagicMock()
        spy.return_value.id = "task-id"
        target = f"purplex.problems_app.handlers.{name}.handler.enqueue"
        patches.append(patch(target, spy))
        spies[name] = spy
    for p in patches:
        p.start()
    yield spies
    for p in patches:
        p.stop()


def submit_as(user, problem):
    membership = ProblemSetMembershipFactory(problem=problem)
    client = APIClient()
    client.force_authenticate(user)
    return client.post(
        "/api/submit/",
        {
            "problem_slug": problem.slug,
            "problem_set_slug": membership.problem_set.slug,
            "raw_input": DESCRIPTION,
        },
        format="json",
    )


@pytest.mark.parametrize(
    "problem_type",
    ["eipl", "prompt", "probeable_spec"],
)
def test_ai_types_declare_consent(problem_type):
    assert get_handler(problem_type).requires_ai_consent() is True


@pytest.mark.parametrize(
    "problem_type", ["mcq", "debug_fix", "probeable_code", "refute"]
)
def test_other_types_do_not(problem_type):
    assert get_handler(problem_type).requires_ai_consent() is False


@pytest.mark.parametrize(("problem_type", "factory"), AI_TYPES)
def test_without_consent_403_before_any_row(problem_type, factory, enqueue_spies):
    user = UserProfileFactory().user
    response = submit_as(user, factory())
    assert response.status_code == 403
    assert response.data["code"] == "consent_required"
    assert response.data["purpose"] == "ai_processing"
    assert Submission.objects.count() == 0
    enqueue_spies[problem_type].assert_not_called()


@pytest.mark.parametrize(("problem_type", "factory"), AI_TYPES)
def test_with_consent_is_queued(problem_type, factory, enqueue_spies):
    user = UserProfileFactory().user
    UserConsentFactory(user=user, consent_type=ConsentType.AI_PROCESSING)
    response = submit_as(user, factory())
    assert response.status_code == 202, response.data
    assert Submission.objects.count() == 1
    enqueue_spies[problem_type].assert_called_once()


@pytest.mark.parametrize(
    "factory",
    [DebugFixProblemFactory, ProbeableCodeProblemFactory, McqProblemFactory],
)
def test_non_ai_types_need_no_consent(factory, enqueue_spies):
    user = UserProfileFactory().user
    response = submit_as(user, factory())
    assert response.status_code != 403


@pytest.mark.parametrize(("problem_type", "factory"), AI_TYPES)
def test_embed_visitor_without_consent_is_refused_and_not_counted(
    problem_type, factory, enqueue_spies, settings, demo_counters
):
    settings.DEMO_EMBED_ENABLED = True
    embed = EmbedFactory(problem=factory())
    _, token = visitor(embed)
    with patch(
        "purplex.embed.services.session_service.demo_queue_is_healthy",
        return_value=True,
    ):
        response = embed_client(token).post(
            "/api/submit/",
            {"problem_slug": embed.problem.slug, "raw_input": DESCRIPTION},
            format="json",
        )
        assert response.status_code == 403
        assert response.data["code"] == "consent_required"
        assert Submission.objects.count() == 0
        assert list(demo_counters.scan_iter(match=demo_limits._key("subs", "*"))) == []

        # After Start on the notice (the consent endpoint) it goes through.
        assert embed_client(token).post("/api/embed/consent/").status_code == 201
        response = embed_client(token).post(
            "/api/submit/",
            {"problem_slug": embed.problem.slug, "raw_input": DESCRIPTION},
            format="json",
        )
    assert response.status_code == 202, response.data
    assert enqueue_spies[problem_type].call_args.args[3]["celery_queue"] == "demo"
