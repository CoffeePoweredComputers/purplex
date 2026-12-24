"""When a student gets the reference solution (#159).

Before a submission: only for the types that show it as the code to explain or
refute, whatever the segmentation setting. For Prompt and Probeable Spec it is
the hidden answer: it comes with the segment analysis of a submission that
passed every test, because the analysis maps the student's words onto it.
"""

from unittest.mock import MagicMock, patch

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.tasks.pipeline import (
    _build_cached_eipl_result,
    execute_eipl_pipeline,
)
from tests.embed_helpers import embed_client, visitor
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    EmbedFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetMembershipFactory,
    PromptProblemFactory,
    RefuteProblemFactory,
    SegmentationAnalysisFactory,
    SubmissionFactory,
    TestCaseFactory,
    UserFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

MARKER = "zq_reference_marker"
SOLUTION = f"def target(alpha):\n    {MARKER} = alpha\n    return alpha"

# type: (factory, whether its students see the code before they submit)
TYPES = {
    "eipl": (EiplProblemFactory, True),
    "refute": (RefuteProblemFactory, True),
    "prompt": (PromptProblemFactory, False),
    "probeable_spec": (ProbeableSpecProblemFactory, False),
    "probeable_code": (ProbeableCodeProblemFactory, False),
    "debug_fix": (DebugFixProblemFactory, False),
}
SEGMENTED = ["eipl", "prompt", "probeable_spec"]


def build(problem_type, segmentation=True):
    kwargs = {}
    if problem_type != "refute":  # not a SpecProblem: no segmentation
        kwargs["segmentation_config"] = {"enabled": segmentation}
    return TYPES[problem_type][0](reference_solution=SOLUTION, is_active=True, **kwargs)


@pytest.mark.parametrize("segmentation", [True, False], ids=["segmented", "plain"])
@pytest.mark.parametrize("problem_type", list(TYPES))
class TestBeforeSubmission:
    @staticmethod
    def _assert_code(response, payload, problem_type):
        shown = TYPES[problem_type][1]
        assert payload["reference_solution"] == (SOLUTION if shown else None)
        assert (MARKER in response.content.decode()) is shown

    def test_problem_set(self, authenticated_client, problem_type, segmentation):
        problem = build(problem_type, segmentation)
        problem_set = ProblemSetMembershipFactory(problem=problem).problem_set
        response = authenticated_client.get(
            reverse("problem_set_detail", args=[problem_set.slug])
        )
        (payload,) = response.json()["problems"]
        if problem_type in SEGMENTED:
            assert payload["feedback_config"]["show_segmentation"] is segmentation
        self._assert_code(response, payload, problem_type)

    def test_problem_detail(self, authenticated_client, problem_type, segmentation):
        problem = build(problem_type, segmentation)
        ProblemSetMembershipFactory(problem=problem)
        response = authenticated_client.get(
            reverse("problem_detail", args=[problem.slug])
        )
        self._assert_code(response, response.json(), problem_type)

    def test_embed(self, settings, problem_type, segmentation):
        settings.DEMO_EMBED_ENABLED = True
        _, token = visitor(EmbedFactory(problem=build(problem_type, segmentation)))
        response = embed_client(token).get(reverse("embed_problem"))
        self._assert_code(response, response.json(), problem_type)


def submitted(user, problem, **kwargs):
    """A graded submission with a segment analysis; by default it passed."""
    fields = {"passed_all_tests": True, "score": 100, **kwargs}
    submission = SubmissionFactory(
        user=user,
        problem=problem,
        problem_set=ProblemSetMembershipFactory(problem=problem).problem_set,
        submission_type=problem.problem_type,
        completion_status="complete",
        execution_status="completed",
        **fields,
    )
    SegmentationAnalysisFactory(submission=submission)
    return submission


def results(user, submission) -> dict:
    """Every place ``user`` can read the submission's result: name -> response."""
    client = APIClient()
    client.force_authenticate(user=user)
    slug = submission.problem.slug
    urls = {
        "history": reverse("submission_history", args=[slug]),
        "last": reverse("last_submission", args=[slug])
        + f"?problem_set_slug={submission.problem_set.slug}",
    }
    responses = {name: client.get(url) for name, url in urls.items()}
    assert {r.status_code for r in responses.values()} == {200}
    return responses


@pytest.mark.parametrize("problem_type", SEGMENTED)
class TestWithTheResult:
    # A score of 50 is a pass whose explanation was too detailed.
    @pytest.mark.parametrize("score", [100, 50])
    def test_a_passed_submission_brings_the_code(self, user, problem_type, score):
        submission = submitted(user, build(problem_type), score=score)
        # What the live result (SSE) carries, too.
        live = get_handler(problem_type).serialize_result(submission)
        assert live["segmentation"]["reference_code"] == SOLUTION
        responses = results(user, submission)
        (attempt,) = responses["history"].json()["submissions"]
        assert attempt["segmentation"]["reference_code"] == SOLUTION
        last = responses["last"].json()
        assert last["segmentation"]["reference_code"] == SOLUTION

    @pytest.mark.parametrize(
        "fields",
        [
            {"passed_all_tests": False, "score": 40},
            # No version could be generated: 0 of 0 tests counts as "all".
            {"passed_all_tests": True, "score": 0},
        ],
        ids=["failed", "nothing-tested"],
    )
    def test_an_unsolved_submission_does_not(self, user, problem_type, fields):
        submission = submitted(user, build(problem_type), **fields)
        self._assert_no_code(user, submission)

    def test_nor_does_an_analysis_the_problem_no_longer_shows(self, user, problem_type):
        submission = submitted(user, build(problem_type, segmentation=False))
        self._assert_no_code(user, submission)

    def test_another_student_gets_nothing(self, user, problem_type):
        submission = submitted(user, build(problem_type))
        for name, response in results(UserFactory(), submission).items():
            assert MARKER not in response.content.decode(), name

    @staticmethod
    def _assert_no_code(user, submission):
        live = get_handler(submission.submission_type).serialize_result(submission)
        assert live["segmentation"]["reference_code"] is None
        for name, response in results(user, submission).items():
            assert MARKER not in response.content.decode(), name


PIPELINE = "purplex.problems_app.tasks.pipeline"


@pytest.mark.parametrize("problem_type", SEGMENTED)
class TestLiveResult:
    """What the grading task publishes (and the client reads over SSE)."""

    @pytest.fixture(autouse=True)
    def no_consent_gate(self, settings):
        settings.PRIVACY_ENABLE_AI_CONSENT_GATE = False

    def _grade(self, user, problem_type, versions, passes=True) -> dict:
        problem = build(problem_type)
        TestCaseFactory(problem=problem, inputs=[1], expected_output=1)
        problem_set = ProblemSetMembershipFactory(problem=problem).problem_set
        submission = SubmissionFactory(
            user=user,
            problem=problem,
            problem_set=problem_set,
            submission_type=problem_type,
        )
        docker = MagicMock()
        docker.test_solution.return_value = {
            "testsPassed": int(passes),
            "totalTests": 1,
            "success": passes,
            "results": [
                {
                    "pass": passes,
                    "inputs": [1],
                    "expected_output": 1,
                    "actual_output": 1 if passes else 2,
                }
            ],
        }
        analysis = {
            "success": True,
            "segment_count": 1,
            "comprehension_level": "relational",
            "segments": [{"id": 1, "text": "returns it", "code_lines": [1]}],
        }
        with (
            patch(f"{PIPELINE}.AITestGenerationService") as ai,
            patch(f"{PIPELINE}.SharedDockerServiceContext") as context,
            patch(f"{PIPELINE}.SegmentationService") as segmentation,
            patch(f"{PIPELINE}.publish_progress"),
            patch(f"{PIPELINE}.publish_completion") as publish,
        ):
            ai.return_value.generate_eipl_variations.return_value = {
                "success": True,
                "variations": versions,
                "error": None,
                "model": "test",
            }
            context.return_value.__enter__.return_value = docker
            segmentation.return_value.segment_prompt.return_value = analysis
            execute_eipl_pipeline.apply(
                args=[
                    problem.id,
                    "It returns its argument",
                    user.id,
                    problem_set.id,
                    None,
                    str(submission.submission_id),
                ]
            ).get()
        return publish.call_args.args[1]

    def test_a_pass_brings_the_code(self, user, problem_type):
        result = self._grade(user, problem_type, ["def target(a):\n    return a"])
        assert result["segmentation"]["reference_code"] == SOLUTION
        assert result["result"]["segmentation"]["reference_code"] == SOLUTION

    @pytest.mark.parametrize(
        ("versions", "passes"),
        [(["def target(a):\n    return 2"], False), ([], True)],
        ids=["failed", "no-version-generated"],
    )
    def test_anything_else_does_not(self, user, problem_type, versions, passes):
        result = self._grade(user, problem_type, versions, passes)
        assert MARKER not in str(result)

    def test_a_retried_task_sends_the_same(self, user, problem_type):
        solved = _build_cached_eipl_result(submitted(user, build(problem_type)))
        assert solved["segmentation"]["reference_code"] == SOLUTION
        failed = submitted(user, build(problem_type), passed_all_tests=False, score=40)
        assert MARKER not in str(_build_cached_eipl_result(failed))
