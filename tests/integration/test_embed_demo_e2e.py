"""A demo visit end to end in eager mode, for every problem type.

Session, consent (the notice's Start), the embed's problem, submit, and the
result payload the embed page reads (purplex/client/src/embed/embedResults.ts):
the SSE completion event for the async types, the submit response for the
synchronous ones (MCQ, Refute). Celery runs eagerly (as in E2E), the LLM is
the dev mock and the sandbox a fake that grades on the host like the real
service; probes and counterexamples run the real oracle. Debug-fix, EiPL and
Prompt also run in Java and C.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from rest_framework.test import APIClient

from purplex.problems_app.services import oracle_sandbox, test_grading
from purplex.problems_app.services.segmentation_service import SegmentationService
from purplex.submissions.models import Submission
from purplex.users_app.models import AccountKind
from tests.embed_helpers import embed_client
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    EmbedFactory,
    McqProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemHintFactory,
    PromptProblemFactory,
    RefuteProblemFactory,
    TestCaseFactory,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.django_db,
    pytest.mark.usefixtures("demo_counters"),
]

PIPELINE = "purplex.problems_app.tasks.pipeline"
DESCRIPTION = "It returns twice the number it is given."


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
    """The fake sandbox and the recorded SSE completion events."""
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
        patch(f"{PIPELINE}.publish_completion") as completion,
        patch.object(SegmentationService, "_log_segmentation_debug"),
        patch.object(SegmentationService, "_log_segmentation_result"),
    ):
        context.return_value.__enter__.return_value = sandbox
        yield SimpleNamespace(sandbox=sandbox, completion=completion)


@pytest.fixture
def oracle_pools():
    """The slot pool of every oracle call of the test, in order."""
    pools = []
    oracle_slot = oracle_sandbox.oracle_slot

    def recording(max_concurrent, pool, *args):
        pools.append(pool)
        return oracle_slot(max_concurrent, pool, *args)

    with patch.object(oracle_sandbox, "oracle_slot", side_effect=recording):
        yield pools


def start_visit(embed):
    """Session and Start on the notice, as the embed page does."""
    response = APIClient().post(
        "/api/embed/session/", {"public_id": embed.public_id}, format="json"
    )
    assert response.status_code == 201, response.data
    client = embed_client(response.data["token"])
    assert client.post("/api/embed/consent/").status_code == 201
    return client


def load_problem(client, problem):
    """The embed page's problem payload (GET /api/embed/problem/)."""
    response = client.get("/api/embed/problem/")
    assert response.status_code == 200, response.data
    assert response.data["slug"] == problem.slug
    assert response.data["problem_type"] == problem.problem_type
    assert response.data["programming_language"] == problem.programming_language
    return response.data


def submit(client, problem, raw_input):
    return client.post(
        "/api/submit/",
        {"problem_slug": problem.slug, "raw_input": raw_input},
        format="json",
    )


def completed_event(eager_demo, response):
    """The one SSE completion event of an async submission."""
    assert response.status_code == 202, response.data
    assert response.data["status"] == "processing"
    assert eager_demo.completion.call_count == 1
    task_id, result = eager_demo.completion.call_args.args
    assert task_id == response.data["task_id"]
    return result


def assert_demo_row(embed, score):
    submission = Submission.objects.get()
    assert submission.user.profile.account_kind == AccountKind.DEMO
    assert submission.problem_set == embed.problem_set
    assert submission.course is None
    assert submission.score == score
    return submission


def assert_envelope(result, problem, user_input):
    """The common fields every result carries (scoreOf, the bridge state)."""
    assert result["problem_type"] == problem.problem_type
    assert result["problem_slug"] == problem.slug
    assert result["score"] == 100
    assert result["is_correct"] is True
    assert result["completion_status"] == "complete"
    assert result["user_input"] == user_input


LANGUAGES = [
    pytest.param({}, id="python"),
    pytest.param({"java": True}, id="java"),
    pytest.param({"c": True}, id="c"),
]


# ─── Debug-fix: the visitor's fixed code, one version ───────────


@pytest.mark.parametrize("language", LANGUAGES)
def test_debug_fix(eager_demo, language):
    problem = DebugFixProblemFactory(is_active=True, **language)
    TestCaseFactory(problem=problem, inputs=[1, 2], expected_output=3)
    embed = EmbedFactory(problem=problem)
    client = start_visit(embed)

    payload = load_problem(client, problem)
    assert payload["reference_solution"] is None
    assert payload["display_config"]["show_reference_code"] is False
    assert payload["input_config"]["initial_code"] == problem.buggy_code

    # The page trims the answer before sending it.
    fixed = problem.reference_solution.strip()
    response = submit(client, problem, fixed)
    result = completed_event(eager_demo, response)
    assert_envelope(result, problem, fixed)
    payload = result["result"]
    assert [v["code"] for v in payload["variations"]] == [fixed]
    [entry] = payload["test_results"]
    assert entry["success"] is True
    assert (entry["testsPassed"], entry["totalTests"]) == (1, 1)
    assert entry["test_results"][0]["isSuccessful"] is True

    submission = assert_demo_row(embed, 100)
    assert submission.celery_task_id == response.data["request_id"]
    assert submission.programming_language == problem.programming_language
    assert eager_demo.sandbox.test_solution.call_count == 1


# ─── EiPL and Prompt: five versions generated from the description ─────


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize(
    "factory",
    [
        pytest.param(EiplProblemFactory, id="eipl"),
        pytest.param(PromptProblemFactory, id="prompt"),
    ],
)
def test_ai_explanation_types(eager_demo, factory, language):
    problem = factory(is_active=True, **language)
    TestCaseFactory(problem=problem, inputs=[2], expected_output=4)
    embed = EmbedFactory(problem=problem)
    client = start_visit(embed)

    payload = load_problem(client, problem)
    if problem.problem_type == "eipl":
        # The code to explain is shown.
        assert payload["reference_solution"] == problem.reference_solution
    else:
        assert payload["reference_solution"] is None
        assert payload["display_config"]["show_image"] is True
        assert payload["display_config"]["image_url"] == problem.image_url

    response = submit(client, problem, DESCRIPTION)
    result = completed_event(eager_demo, response)
    assert_envelope(result, problem, DESCRIPTION)
    payload = result["result"]
    assert len(payload["variations"]) == 5
    assert all(v["code"] for v in payload["variations"])
    assert len(payload["test_results"]) == 5
    assert all(entry["success"] for entry in payload["test_results"])

    submission = assert_demo_row(embed, 100)
    assert submission.code_variations.count() == 5
    assert eager_demo.sandbox.test_solution.call_count == 5


# ─── Probeable Code and Spec: probes, then one graded version ───────


def probe(client, problem, x):
    response = client.post(
        f"/api/problems/{problem.slug}/probe/", {"input": {"x": x}}, format="json"
    )
    assert response.status_code == 200, response.data
    assert response.data["success"] is True
    return response.data["result"]


def test_probeable_code(eager_demo, oracle_pools):
    problem = ProbeableCodeProblemFactory(is_active=True)
    TestCaseFactory(problem=problem, inputs=[2], expected_output=4, order=0)
    TestCaseFactory(problem=problem, inputs=[3], expected_output=6, order=1)
    embed = EmbedFactory(problem=problem)
    client = start_visit(embed)

    payload = load_problem(client, problem)
    assert payload["reference_solution"] is None
    assert payload["probe_config"]["function_name"] == "mystery"

    assert probe(client, problem, 5) == 10
    assert oracle_pools == ["demo"]
    history = client.get(f"/api/problems/{problem.slug}/probe/history/")
    assert [entry["input"] for entry in history.data["history"]] == [{"x": 5}]
    assert client.get(f"/api/problems/{problem.slug}/probe/status/").data["used"] == 1
    # Another visitor of the same embed sees none of these probes.
    other = start_visit(embed)
    assert (
        other.get(f"/api/problems/{problem.slug}/probe/history/").data["history"] == []
    )
    assert other.get(f"/api/problems/{problem.slug}/probe/status/").data["used"] == 0

    code = "def mystery(x):\n    return x * 2"
    result = completed_event(eager_demo, submit(client, problem, code))
    assert_envelope(result, problem, code)
    payload = result["result"]
    assert payload["student_code"] == code
    [entry] = payload["test_results"]
    assert entry["success"] is True
    assert (entry["testsPassed"], entry["totalTests"]) == (2, 2)
    assert entry["lockedCount"] == 0
    assert_demo_row(embed, 100)


def test_probeable_spec(eager_demo, oracle_pools):
    problem = ProbeableSpecProblemFactory(is_active=True)
    TestCaseFactory(problem=problem, inputs=[3], expected_output=9)
    embed = EmbedFactory(problem=problem)
    client = start_visit(embed)

    payload = load_problem(client, problem)
    assert payload["probe_config"]["function_name"] == "discover"
    assert probe(client, problem, 3) == 9
    assert oracle_pools == ["demo"]

    explanation = "It returns the square of the number."
    result = completed_event(eager_demo, submit(client, problem, explanation))
    assert_envelope(result, problem, explanation)
    payload = result["result"]
    assert payload["student_code"]
    assert payload["explanation"] == explanation
    [entry] = payload["test_results"]
    assert entry["success"] is True
    assert "segmentation" in payload
    assert_demo_row(embed, 100)
    assert eager_demo.sandbox.test_solution.call_count == 1


# ─── Synchronous types: the result is in the submit response ────────


def test_mcq(eager_demo):
    problem = McqProblemFactory(is_active=True)
    embed = EmbedFactory(problem=problem)
    client = start_visit(embed)

    payload = load_problem(client, problem)
    # The input's options, and no field naming the correct one anywhere.
    assert [o["id"] for o in payload["input_config"]["options"]] == ["a", "b", "c"]
    assert "is_correct" not in str(payload)

    response = submit(client, problem, "b")
    assert response.status_code == 200, response.data
    assert response.data["status"] == "complete"
    assert_envelope(response.data, problem, "b")
    assert response.data["selected_option"]["id"] == "b"
    assert response.data["correct_option"]["id"] == "b"
    assert_demo_row(embed, 100)
    eager_demo.completion.assert_not_called()


def test_refute(eager_demo, oracle_pools):
    problem = RefuteProblemFactory(is_active=True)
    embed = EmbedFactory(problem=problem)
    client = start_visit(embed)

    payload = load_problem(client, problem)
    assert payload["display_config"]["claim_text"] == problem.claim_text

    # The input's test step, then the submission, both in the demo pool.
    tested = client.post(
        f"/api/problems/{problem.slug}/test-counterexample/",
        {"input": {"x": -5}},
        format="json",
    )
    response = submit(client, problem, '{"x": -5}')
    assert tested.status_code == 200, tested.data
    assert tested.data["claim_disproven"] is True
    assert response.status_code == 200, response.data
    assert response.data["status"] == "complete"
    assert_envelope(response.data, problem, '{"x": -5}')
    assert response.data["claim_disproven"] is True
    assert response.data["input_args"] == {"x": -5}
    assert response.data["result_value"] == -10
    assert response.data["execution_success"] is True
    assert response.data["claim_text"] == problem.claim_text
    assert oracle_pools == ["demo", "demo"]
    assert_demo_row(embed, 100)


# ─── Hints: on the allowlist, scoped to the embed's problem ─────────


def test_hints_reach_the_embed_problem(eager_demo):
    problem = EiplProblemFactory(is_active=True)
    TestCaseFactory(problem=problem, inputs=[2], expected_output=4)
    ProblemHintFactory(problem=problem, hint_type="variable_fade", min_attempts=1)
    embed = EmbedFactory(problem=problem)
    client = start_visit(embed)
    hints_url = f"/api/problems/{problem.slug}/hints/"

    [hint] = client.get(hints_url).data["available_hints"]
    assert (hint["type"], hint["unlocked"]) == ("variable_fade", False)
    assert client.get(f"{hints_url}variable_fade/").status_code == 403

    # One graded attempt unlocks it; the attempt records the hint it used.
    completed_event(eager_demo, submit(client, problem, DESCRIPTION))
    [hint] = client.get(hints_url).data["available_hints"]
    assert hint["unlocked"] is True
    detail = client.get(f"{hints_url}variable_fade/")
    assert detail.status_code == 200, detail.data
    assert detail.data["type"] == "variable_fade"
