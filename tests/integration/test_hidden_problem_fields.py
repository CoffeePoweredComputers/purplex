"""No student-facing endpoint sends a hidden reference solution or signature (#159),
or a multiple-choice answer before the student has submitted one.

Each problem type's reference solution and signature carry marker text that
appears nowhere else. A student with a finished submission then calls every
student-facing endpoint, and the raw response bodies are searched for the
markers of the fields that are hidden for that type.

An MCQ's answer is a flag on each option, and the feedback after a submission
does show it, so TestMcqAnswer sweeps the endpoints without a submission.
"""

import json
from dataclasses import dataclass, field
from typing import Any
from unittest import mock

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from purplex.problems_app import urls as problem_urls
from purplex.problems_app.handlers import get_handler, get_registered_types
from tests.embed_helpers import embed_client, visitor
from tests.factories import (
    CodeVariationFactory,
    CourseEnrollmentFactory,
    CourseFactory,
    CourseProblemSetFactory,
    DebugFixProblemFactory,
    EiplProblemFactory,
    EmbedFactory,
    McqProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemHintFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    PromptProblemFactory,
    RefuteProblemFactory,
    SegmentationAnalysisFactory,
    SubmissionFactory,
    TestCaseFactory,
    TestExecutionFactory,
    UserProgressFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

SOLUTION_MARKER = "zq_reference_marker"
SOLUTION = f"def target(alpha):\n    {SOLUTION_MARKER} = alpha\n    return alpha"
# complex and bytearray are types no other part of a payload mentions.
SIGNATURE = "def target(alpha: complex) -> bytearray"
SIGNATURE_MARKERS = ("complex", "bytearray")

HINT_TYPES = ("variable_fade", "subgoal_highlight", "suggested_trace")


@dataclass
class Case:
    """One problem type and which of the two fields its students may see."""

    factory: Any
    solution_shown: bool
    signature_shown: bool
    raw_input: str = "an answer"
    kwargs: dict = field(default_factory=dict)
    has_code: bool = True

    def build(self):
        fields = (
            {
                "reference_solution": SOLUTION,
                "function_signature": SIGNATURE,
            }
            if self.has_code
            else {}
        )
        return self.factory(is_active=True, **fields, **self.kwargs)


CASES = {
    "eipl": Case(EiplProblemFactory, solution_shown=True, signature_shown=True),
    "prompt": Case(PromptProblemFactory, solution_shown=False, signature_shown=True),
    "debug_fix": Case(
        DebugFixProblemFactory, solution_shown=False, signature_shown=True
    ),
    "probeable_code": Case(
        ProbeableCodeProblemFactory,
        solution_shown=False,
        signature_shown=True,
        # The retired option, as older problems stored it: ignored.
        kwargs={"show_function_signature": False},
    ),
    "probeable_spec": Case(
        ProbeableSpecProblemFactory,
        solution_shown=False,
        signature_shown=True,
        kwargs={
            "show_function_signature": False,
            "segmentation_config": {"enabled": False},
        },
    ),
    # Refute shows the code whose claim the student disproves.
    "refute": Case(
        RefuteProblemFactory,
        solution_shown=True,
        signature_shown=True,
        raw_input='{"alpha": 1}',
    ),
    "mcq": Case(
        McqProblemFactory,
        solution_shown=False,
        signature_shown=False,
        raw_input="a",
        has_code=False,
    ),
}

all_types = pytest.mark.parametrize("problem_type", list(CASES))
probeable_types = pytest.mark.parametrize(
    "problem_type", ["probeable_code", "probeable_spec"]
)


@dataclass
class World:
    """A student enrolled in a course whose set holds one problem."""

    client: APIClient
    problem: Any
    problem_set: Any
    course: Any


@pytest.fixture
def world(user, problem_type):
    """The problem with test cases, hints, progress and a finished submission."""
    case = CASES[problem_type]
    problem = case.build()
    problem_set = ProblemSetMembershipFactory(problem=problem).problem_set
    course = CourseFactory()
    CourseProblemSetFactory(course=course, problem_set=problem_set)
    CourseEnrollmentFactory(course=course, user=user)
    for hint_type in HINT_TYPES:
        ProblemHintFactory(problem=problem, hint_type=hint_type, min_attempts=0)
    UserProgressFactory(user=user, problem=problem, problem_set=problem_set)

    submission = SubmissionFactory(
        user=user,
        problem=problem,
        problem_set=problem_set,
        submission_type=problem_type,
        raw_input=case.raw_input,
        processed_code="def target(alpha):\n    return None",
        completion_status="complete",
        execution_status="completed",
    )
    if problem_type not in ("mcq", "refute"):  # these run no test cases
        variation = CodeVariationFactory(submission=submission)
        TestExecutionFactory(
            submission=submission, code_variation=variation, passed=False
        )
        TestCaseFactory(problem=problem, is_hidden=True)
    if problem_type in ("eipl", "prompt", "probeable_spec"):
        SegmentationAnalysisFactory(submission=submission)

    client = APIClient()
    client.force_authenticate(user=user)
    return World(client, problem, problem_set, course)


# URL name -> keyword arguments, for the GET endpoints every type answers.
def student_get_urls(world) -> dict[str, list[str]]:
    slug = world.problem.slug
    set_slug = world.problem_set.slug
    course_id = world.course.course_id
    return {
        "problem_list": [reverse("problem_list")],
        "problem_detail": [reverse("problem_detail", args=[slug])],
        "problem_set_list": [reverse("problem_set_list")],
        "problem_set_detail": [reverse("problem_set_detail", args=[set_slug])],
        "category_list": [reverse("category_list")],
        "activity_types": [reverse("activity_types")],
        "programming_languages": [reverse("programming_languages")],
        "submission_history": [
            reverse("submission_history", args=[slug]),
            reverse("submission_history", args=[slug])
            + f"?problem_set_slug={set_slug}",
        ],
        "user_progress_all": [reverse("user_progress_all")],
        "user_progress_problem": [
            reverse("user_progress_problem", args=[slug]),
            reverse("user_progress_problem", args=[slug])
            + f"?problem_set_slug={set_slug}",
        ],
        "problem_set_progress": [reverse("problem_set_progress", args=[set_slug])],
        "last_submission": [
            reverse("last_submission", args=[slug]) + f"?problem_set_slug={set_slug}"
        ],
        "problem_hint_availability": [
            reverse("problem_hint_availability", args=[slug])
        ],
        "problem_hint_detail": [
            reverse("problem_hint_detail", args=[slug, hint_type])
            for hint_type in HINT_TYPES
        ],
        "student_enrolled_courses": [reverse("student_enrolled_courses")],
        "course_lookup": [],  # POST, covered below
        "student_course_detail": [reverse("student_course_detail", args=[course_id])],
        "student_course_progress": [
            reverse("student_course_progress", args=[course_id])
        ],
    }


# Student endpoints the GET sweep leaves out, and where they are covered.
NOT_SWEPT = {
    "probe_oracle": "TestProbeEndpoints",
    "probe_status": "TestProbeEndpoints",
    "probe_history": "TestProbeEndpoints",
    "refute_test": "refute only, whose code and signature are shown",
    "submit_activity": "answers a task id or the result type_specific repeats",
    "task_stream": "streams handler.serialize_result, in submission_history",
    "task_batch_stream": "streams handler.serialize_result, in submission_history",
    "activity_event_create": "writes only; echoes no problem",
    "course_enroll": "writes only; returns the course",
}


def assert_no_hidden_field(body: str, case: Case, where: str) -> None:
    if not case.solution_shown:
        assert SOLUTION_MARKER not in body, f"reference solution sent by {where}"
    if not case.signature_shown:
        for marker in SIGNATURE_MARKERS:
            assert marker not in body, f"signature type {marker} sent by {where}"


def set_payload(world) -> dict:
    """The problem as GET /api/problem-sets/<slug>/ sends it."""
    url = reverse("problem_set_detail", args=[world.problem_set.slug])
    (payload,) = world.client.get(url).json()["problems"]
    return payload


def detail_payload(world) -> dict:
    """The problem as GET /api/problems/<slug>/ sends it."""
    response = world.client.get(reverse("problem_detail", args=[world.problem.slug]))
    assert response.status_code == 200
    return response.json()


class TestCoverage:
    """The sweep below stays complete as types and endpoints are added."""

    def test_every_problem_type_has_a_case(self):
        assert set(CASES) == set(get_registered_types())

    @pytest.mark.parametrize("problem_type", ["eipl"])
    def test_every_student_endpoint_is_swept_or_accounted_for(self, world):
        student_urls = {
            pattern.name
            for pattern in problem_urls.urlpatterns
            if not str(pattern.pattern).startswith(("admin/", "instructor/"))
        }
        assert student_urls == set(student_get_urls(world)) | set(NOT_SWEPT)


@all_types
class TestStudentEndpoints:
    def test_no_endpoint_sends_a_hidden_field(self, world, problem_type):
        case = CASES[problem_type]
        for name, urls in student_get_urls(world).items():
            for url in urls:
                response = world.client.get(url)
                assert response.status_code == 200, f"{url}: {response.content}"
                assert_no_hidden_field(response.content.decode(), case, name)

    def test_course_lookup_sends_no_hidden_field(self, world, problem_type):
        response = world.client.post(
            reverse("course_lookup"),
            {"course_id": world.course.course_id},
            format="json",
        )
        assert response.status_code == 200
        assert_no_hidden_field(
            response.content.decode(), CASES[problem_type], "course_lookup"
        )

    def test_data_export_sends_no_hidden_field(self, world, problem_type):
        response = world.client.get(reverse("data_export"))
        assert response.status_code == 200
        assert_no_hidden_field(
            response.content.decode(), CASES[problem_type], "data_export"
        )

    def test_shown_fields_are_sent_and_hidden_ones_are_null(self, world, problem_type):
        """Both problem payloads agree, and shown fields still arrive."""
        case = CASES[problem_type]
        solution = SOLUTION if case.solution_shown else None
        signature = SIGNATURE if case.signature_shown else None
        for payload in (detail_payload(world), set_payload(world)):
            assert payload["reference_solution"] == solution
            assert payload["function_signature"] == signature

    def test_embed_sends_no_hidden_field(self, settings, problem_type):
        settings.DEMO_EMBED_ENABLED = True
        case = CASES[problem_type]
        embed = EmbedFactory(problem=case.build())
        _, token = visitor(embed)
        response = embed_client(token).get(reverse("embed_problem"))
        assert response.status_code == 200
        assert_no_hidden_field(response.content.decode(), case, "embed_problem")
        assert response.json()["reference_solution"] == (
            SOLUTION if case.solution_shown else None
        )

    def test_a_failing_handler_withholds_both_fields(self, world, problem_type):
        """Without a config nothing says the fields are shown: send neither."""
        with mock.patch.object(
            type(get_handler(problem_type)),
            "get_problem_config",
            side_effect=RuntimeError("broken problem"),
        ):
            payloads = (detail_payload(world), set_payload(world))
        for payload in payloads:
            assert payload["reference_solution"] is None
            assert payload["function_signature"] is None
            assert SOLUTION_MARKER not in json.dumps(payload)


@probeable_types
class TestProbeEndpoints:
    """Probe replies must not name the types of a hidden signature."""

    @pytest.fixture(autouse=True)
    def _no_limits(self, settings):
        settings.RATELIMIT_ENABLE = False

    @pytest.mark.parametrize("name", ["probe_status", "probe_history"])
    def test_reads(self, world, problem_type, name):
        response = world.client.get(reverse(name, args=[world.problem.slug]))
        assert response.status_code == 200
        assert_no_hidden_field(response.content.decode(), CASES[problem_type], name)

    @pytest.mark.parametrize(
        "probe_input", [{"alpha": 1}, {"alpha": "x"}, {}, {"beta": 1}]
    )
    def test_probe(self, world, problem_type, probe_input):
        response = world.client.post(
            reverse("probe_oracle", args=[world.problem.slug]),
            {"input": probe_input},
            format="json",
        )
        assert response.status_code in (200, 400)
        assert_no_hidden_field(
            response.content.decode(), CASES[problem_type], "probe_oracle"
        )

    def test_failing_oracle_hides_its_error(self, world, problem_type):
        """An exception raised by the reference solution can quote it."""
        world.problem.reference_solution = (
            "def target(alpha):\n"
            f"    raise TypeError('{SOLUTION_MARKER} needs complex, not int')"
        )
        world.problem.save()
        response = world.client.post(
            reverse("probe_oracle", args=[world.problem.slug]),
            {"input": {"alpha": 1}},
            format="json",
        )
        assert response.status_code == 200
        assert response.json()["success"] is False
        assert_no_hidden_field(
            response.content.decode(), CASES[problem_type], "probe_oracle"
        )


@probeable_types
class TestShownSignature:
    def test_detail_sends_a_signature_the_instructor_shows(self, user, problem_type):
        problem = CASES[problem_type].build()
        problem.show_function_signature = True
        problem.save()
        problem_set = ProblemSetMembershipFactory(problem=problem).problem_set
        client = APIClient()
        client.force_authenticate(user=user)
        payload = detail_payload(World(client, problem, problem_set, None))
        assert payload["function_signature"] == SIGNATURE
        assert payload["reference_solution"] is None


class TestDetailSendsNoOtherAnswer:
    """The detail view must not start sending answers it never sent."""

    @pytest.mark.parametrize("problem_type", ["mcq"])
    def test_mcq_options(self, world):
        assert "is_correct" not in json.dumps(detail_payload(world))

    @pytest.mark.parametrize("problem_type", ["refute"])
    def test_refute_counterexample(self, world):
        payload = detail_payload(world)
        assert "expected_counterexample" not in payload
        assert "claim_predicate" not in payload


# Every option has an explanation: any of them gives the answer away.
EXPLANATION_MARKER = "zq_explanation_marker"
MCQ_ANSWER_MARKERS = (EXPLANATION_MARKER, "is_correct", "correct_option")
# allow_multiple -> the ids of the correct options
MCQ_CORRECT_IDS = {False: ["b"], True: ["b", "c"]}


def mcq_options(correct_ids) -> list[dict]:
    return [
        {
            "id": option_id,
            "text": f"Option {option_id}",
            "is_correct": option_id in correct_ids,
            "explanation": f"{EXPLANATION_MARKER}_{option_id}",
        }
        for option_id in "abcd"
    ]


def assert_no_mcq_answer(response, where: str) -> None:
    assert response.status_code == 200, f"{where}: {response.content}"
    body = response.content.decode()
    for marker in MCQ_ANSWER_MARKERS:
        assert marker not in body, f"{marker} sent by {where}"


@pytest.mark.parametrize("allow_multiple", [False, True], ids=["single", "multiple"])
class TestMcqAnswer:
    """The correct options are sent with the result, never before it."""

    @pytest.fixture
    def problem(self, allow_multiple):
        return McqProblemFactory(
            is_active=True,
            allow_multiple=allow_multiple,
            options=mcq_options(MCQ_CORRECT_IDS[allow_multiple]),
        )

    @pytest.fixture
    def fresh(self, user, problem):
        """An enrolled student who has not answered yet."""
        problem_set = ProblemSetMembershipFactory(problem=problem).problem_set
        course = CourseFactory()
        CourseProblemSetFactory(course=course, problem_set=problem_set)
        CourseEnrollmentFactory(course=course, user=user)
        for hint_type in HINT_TYPES:
            ProblemHintFactory(problem=problem, hint_type=hint_type, min_attempts=0)
        client = APIClient()
        client.force_authenticate(user=user)
        return World(client, problem, problem_set, course)

    def _submit(self, world, selected_ids, allow_multiple):
        raw_input = json.dumps(selected_ids) if allow_multiple else selected_ids[0]
        response = world.client.post(
            reverse("submit_activity"),
            {
                "problem_slug": world.problem.slug,
                "problem_set_slug": world.problem_set.slug,
                "course_id": world.course.course_id,
                "raw_input": raw_input,
            },
            format="json",
        )
        assert response.status_code == 200, response.content
        return response.json()

    def test_no_endpoint_sends_it_before_a_submission(self, fresh):
        for name, urls in student_get_urls(fresh).items():
            for url in urls:
                assert_no_mcq_answer(fresh.client.get(url), name)
        lookup = fresh.client.post(
            reverse("course_lookup"),
            {"course_id": fresh.course.course_id},
            format="json",
        )
        assert_no_mcq_answer(lookup, "course_lookup")
        assert_no_mcq_answer(fresh.client.get(reverse("data_export")), "data_export")

    def test_embed_does_not_send_it(self, settings, problem):
        settings.DEMO_EMBED_ENABLED = True
        _, token = visitor(EmbedFactory(problem=problem))
        response = embed_client(token).get(reverse("embed_problem"))
        assert_no_mcq_answer(response, "embed_problem")
        assert response.json()["options"] == [
            {"id": option_id, "text": f"Option {option_id}"} for option_id in "abcd"
        ]

    def test_problem_set_sends_what_the_input_needs(self, fresh):
        """Exactly id and text, so a new option field cannot leak unnoticed."""
        payload = set_payload(fresh)
        expected = [
            {"id": option_id, "text": f"Option {option_id}"} for option_id in "abcd"
        ]
        assert payload["options"] == expected
        assert payload["input_config"]["options"] == expected

    def test_payload_does_not_depend_on_the_answer(self, fresh):
        before = set_payload(fresh)
        fresh.problem.options = mcq_options(["a"])
        fresh.problem.save()
        assert set_payload(fresh) == before

    def test_a_failing_handler_withholds_the_options(self, fresh):
        with mock.patch.object(
            type(get_handler("mcq")),
            "get_problem_config",
            side_effect=RuntimeError("broken problem"),
        ):
            payload = set_payload(fresh)
        assert payload["options"] is None

    def test_a_wrong_answer_is_told_the_correct_one(self, fresh, allow_multiple):
        result = self._submit(fresh, ["a"], allow_multiple)
        correct = [
            {
                "id": option_id,
                "text": f"Option {option_id}",
                "explanation": f"{EXPLANATION_MARKER}_{option_id}",
            }
            for option_id in MCQ_CORRECT_IDS[allow_multiple]
        ]
        assert result["is_correct"] is False
        assert result["score"] == 0
        assert result["selected_options"] == [{"id": "a", "text": "Option a"}]
        assert result["correct_options"] == correct
        assert result["correct_option"] == correct[0]

        # Reopening the problem shows the same feedback from the history...
        url = reverse("submission_history", args=[fresh.problem.slug])
        (attempt,) = fresh.client.get(url).json()["submissions"]
        assert attempt["type_specific"]["is_correct"] is False
        assert attempt["type_specific"]["correct_options"] == correct
        # ...while the problem itself still does not carry the answer.
        response = fresh.client.get(
            reverse("problem_set_detail", args=[fresh.problem_set.slug])
        )
        assert_no_mcq_answer(response, "problem_set_detail")

    def test_the_correct_answer_is_graded_correct(self, fresh, allow_multiple):
        result = self._submit(fresh, MCQ_CORRECT_IDS[allow_multiple], allow_multiple)
        assert result["is_correct"] is True
        assert result["score"] == 100
        assert result["completion_status"] == "complete"

    @pytest.mark.parametrize("prefix", ["admin", "instructor"])
    def test_editor_still_gets_it(self, prefix, admin_client, admin_user, problem):
        problem.created_by = admin_user
        problem.save()
        response = admin_client.get(
            reverse(f"{prefix}_problem_detail", args=[problem.slug])
        )
        assert response.status_code == 200
        assert response.json()["options"] == problem.options


class TestDetailAccess:
    """A problem opens only through a problem set a student may open."""

    @pytest.fixture
    def problem(self):
        return EiplProblemFactory(is_active=True)

    def _status(self, client, problem):
        return client.get(reverse("problem_detail", args=[problem.slug])).status_code

    def test_in_a_public_set(self, authenticated_client, problem):
        ProblemSetMembershipFactory(problem=problem)
        assert self._status(authenticated_client, problem) == 200

    def test_in_a_private_set_only(self, authenticated_client, problem):
        private = ProblemSetFactory(is_public=False)
        ProblemSetMembershipFactory(problem=problem, problem_set=private)
        url = reverse("problem_set_detail", args=[private.slug])
        assert authenticated_client.get(url).status_code == 404
        assert self._status(authenticated_client, problem) == 404

    def test_in_no_set(self, authenticated_client, problem):
        assert self._status(authenticated_client, problem) == 404

    def test_in_a_private_and_a_public_set(self, authenticated_client, problem):
        private = ProblemSetFactory(is_public=False)
        ProblemSetMembershipFactory(problem=problem, problem_set=private)
        ProblemSetMembershipFactory(problem=problem)
        assert self._status(authenticated_client, problem) == 200

    def test_inactive_in_a_public_set(self, authenticated_client):
        problem = EiplProblemFactory(is_active=False)
        ProblemSetMembershipFactory(problem=problem)
        assert self._status(authenticated_client, problem) == 404

    def test_anonymous_is_refused(self, api_client, problem):
        ProblemSetMembershipFactory(problem=problem)
        assert self._status(api_client, problem) in (401, 403)

    @pytest.mark.parametrize("prefix", ["admin", "instructor"])
    def test_editor_still_loads_the_whole_problem(
        self, prefix, admin_client, admin_user
    ):
        """The editor reads its own endpoints, not the student one."""
        problem = ProbeableCodeProblemFactory(
            reference_solution=SOLUTION,
            function_signature=SIGNATURE,
            show_function_signature=False,
            created_by=admin_user,
        )
        response = admin_client.get(
            reverse(f"{prefix}_problem_detail", args=[problem.slug])
        )
        assert response.status_code == 200
        assert response.json()["reference_solution"] == SOLUTION
        assert response.json()["function_signature"] == SIGNATURE
