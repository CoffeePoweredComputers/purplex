"""Hidden tests never reach students, on any channel (#165).

Every value of a hidden test is a sentinel containing ``LEAK``; a student's
response must not contain it anywhere, only the counts. Course staff get the
same responses in full. The results are made by the real submission endpoint
and pipelines (Celery eager, mock LLM, a fake sandbox that grades on the host).
"""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from celery.signals import task_success
from django.core.cache import cache
from django.db import DataError
from django.test import Client
from django.urls import reverse
from rest_framework.test import APIClient

from purplex.embed.services import session_service
from purplex.problems_app.handlers.student_tests import RUN_STOPPED_MESSAGE
from purplex.problems_app.services import test_grading
from purplex.problems_app.services.course_service import CourseService
from purplex.problems_app.services.mock_openai import _MockCompletions
from purplex.problems_app.services.segmentation_service import SegmentationService
from purplex.problems_app.services.task_ownership_service import (
    submission_context_key,
)
from purplex.problems_app.tasks import pipeline
from purplex.problems_app.views import sse
from purplex.submissions.models import Submission, TestExecution
from purplex.users_app.services.authentication_service import AuthenticationService
from purplex.users_app.services.data_export_service import DataExportService
from tests.embed_helpers import embed_client, pl_visitor, visitor
from tests.factories import (
    CodeVariationFactory,
    CourseEnrollmentFactory,
    CourseFactory,
    CourseInstructorFactory,
    CourseProblemSetFactory,
    DebugFixProblemFactory,
    EiplProblemFactory,
    EmbedFactory,
    McqProblemFactory,
    PrairieLearnEmbedFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetMembershipFactory,
    PromptProblemFactory,
    RefuteProblemFactory,
    SubmissionFactory,
    TestCaseFactory,
    TestExecutionFactory,
    UserProfileFactory,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.django_db,
    pytest.mark.usefixtures("demo_counters"),
]

PIPELINE = "purplex.problems_app.tasks.pipeline"
LEAK = "LEAK"
CODE_TYPES = {
    "eipl": EiplProblemFactory,
    "prompt": PromptProblemFactory,
    "debug_fix": DebugFixProblemFactory,
    "probeable_code": ProbeableCodeProblemFactory,
    "probeable_spec": ProbeableSpecProblemFactory,
}
ALL_TYPES = {**CODE_TYPES, "mcq": McqProblemFactory, "refute": RefuteProblemFactory}
LADDER_TYPES = ("probeable_code", "probeable_spec")
STAFF = ("instructor", "ta", "admin", "author")

# In test order: (name, hidden, outcome). A hidden failure comes first, so a
# ladder that counted it would show it in detail and lock everything else.
TESTS = [
    ("LEAK-1", True, "wrong"),
    ("seen-2", False, "pass"),
    ("LEAK-3", True, "error"),
    ("seen-4", False, "wrong"),
    ("LEAK-5", True, "pass"),
    ("seen-6", False, "pass"),
]
HIDDEN_COUNTS = {"passed": 1, "total": 3}


def add_tests(problem):
    for order, (name, hidden, _) in enumerate(TESTS):
        TestCaseFactory(
            problem=problem,
            inputs=[f"{name}-input"],
            expected_output=f"{name}-expected",
            description=f"{name}-description",
            is_hidden=hidden,
            order=order,
        )


def graded(code, function_name, test_cases, **kwargs):
    """What the sandbox service returns for ``TESTS``."""
    records = {}
    for index, (name, _, outcome) in enumerate(TESTS):
        records[index] = {
            "pass": {"value": f"{name}-expected"},
            "wrong": {"value": f"{name}-actual"},
            "error": {"error": f"{name}-error"},
        }[outcome]
    return test_grading.grade(test_cases, records, function_name)


def all_pass(code, function_name, test_cases, **kwargs):
    records = {i: {"value": tc["expected_output"]} for i, tc in enumerate(test_cases)}
    return test_grading.grade(test_cases, records, function_name)


def stopped(code, function_name, test_cases, **kwargs):
    """A run that printed its inputs and then ended the process."""
    output = "\n".join(str(tc["inputs"]) for tc in test_cases)
    return test_grading.failed_run(
        test_cases,
        function_name,
        error=output,
        row_error=output,
        row_error_type=test_grading.RUN_STOPPED_ERROR_TYPE,
    )


@pytest.fixture
def grader(settings):
    """The pipelines' surroundings; records every event sent to the browser."""
    settings.CELERY_TASK_ALWAYS_EAGER = True
    # A failed task fails its result, not the submit request (as in production).
    settings.CELERY_TASK_EAGER_PROPAGATES = False
    settings.USE_MOCK_OPENAI = True
    settings.PRIVACY_ENABLE_AI_CONSENT_GATE = False
    settings.DEMO_EMBED_ENABLED = True
    sandbox = MagicMock()
    sandbox.test_solution.side_effect = graded
    events, returned = [], []

    def record(channel, event, event_type, **kwargs):
        events.append(json.loads(json.dumps(event)))
        return True

    def keep(result, **kwargs):
        returned.append(json.loads(json.dumps(result)))

    task_success.connect(keep)
    with (
        patch(f"{PIPELINE}.SharedDockerServiceContext") as context,
        patch(f"{PIPELINE}._publish_to_redis", side_effect=record),
        patch.object(session_service, "demo_queue_is_healthy", return_value=True),
        patch.object(SegmentationService, "_log_segmentation_debug"),
        patch.object(SegmentationService, "_log_segmentation_result"),
    ):
        context.return_value.__enter__.return_value = sandbox
        yield SimpleNamespace(sandbox=sandbox, events=events, returned=returned)
    task_success.disconnect(keep)


def make_world(problem_type, viewer="student"):
    """A problem in a course, and ``viewer`` enrolled in it."""
    problem = ALL_TYPES[problem_type](is_active=True)
    add_tests(problem)
    problem_set = ProblemSetMembershipFactory(
        problem=problem, problem_set__is_public=True
    ).problem_set
    course = CourseFactory()
    CourseProblemSetFactory(course=course, problem_set=problem_set)
    user = UserProfileFactory(role="admin" if viewer == "admin" else "user").user
    CourseEnrollmentFactory(course=course, user=user)
    if viewer in ("instructor", "ta"):
        role = "primary" if viewer == "instructor" else "ta"
        CourseInstructorFactory(course=course, user=user, role=role)
    if viewer == "author":
        problem.created_by = user
        problem.save()
    client = APIClient()
    client.force_authenticate(user=user)
    return SimpleNamespace(
        client=client,
        user=user,
        problem=problem,
        problem_set=problem_set,
        course=course,
    )


def submit(client, problem, **extra):
    raw_input = {
        "debug_fix": f"def {getattr(problem, 'function_name', 'f')}(a):\n    return a",
        "probeable_code": (
            f"def {getattr(problem, 'function_name', 'f')}(a):\n    return a"
        ),
    }.get(problem.problem_type, "It returns the value it is given, unchanged.")
    response = client.post(
        reverse("submit_activity"),
        {"problem_slug": problem.slug, "raw_input": raw_input, **extra},
        format="json",
    )
    assert response.status_code == 202, response.content
    return response.json()["task_id"]


def submit_in(world):
    return submit(
        world.client,
        world.problem,
        problem_set_slug=world.problem_set.slug,
        course_id=world.course.course_id,
    )


def stream(user, task_id, result) -> str:
    """The SSE stream of a finished task whose stored result is ``result``."""
    stored = MagicMock()
    stored.ready.return_value = True
    stored.successful.return_value = not isinstance(result, Exception)
    stored.result = stored.info = result
    token = AuthenticationService.create_sse_session(user)
    with (
        patch.object(sse, "AsyncResult", return_value=stored),
        patch.object(sse.redis, "Redis"),
    ):
        response = Client().get(
            reverse("task_stream", args=[task_id]) + f"?sse_token={token}"
        )
        assert response.status_code == 200
        return b"".join(response.streaming_content).decode()


def completed(grader) -> dict:
    (event,) = [e for e in grader.events if e["type"] == "completed"]
    return event["result"]


def retried_result(submission) -> dict:
    """The completion event of a task that finds its submission graded."""
    build = {
        "debug_fix": pipeline._build_cached_debug_fix_result,
        "probeable_code": pipeline._build_cached_probeable_code_result,
    }.get(submission.problem.problem_type, pipeline._build_cached_eipl_result)
    return build(submission)


def get(world, name, *args, **query):
    response = world.client.get(reverse(name, args=args), query)
    assert response.status_code == 200, response.content
    return response


def result_responses(world) -> dict:
    """Every GET endpoint that sends results or progress to a student."""
    slug, set_slug = world.problem.slug, world.problem_set.slug
    where = {"problem_set_slug": set_slug, "course_id": world.course.course_id}
    return {
        "history": get(world, "submission_history", slug, **where),
        "history_all": get(world, "submission_history", slug),
        "last": get(world, "last_submission", slug, **where),
        "last_all": get(world, "last_submission", slug),
        "progress": get(world, "user_progress_problem", slug, **where),
        "progress_all": get(world, "user_progress_all"),
        "set_progress": get(
            world,
            "problem_set_progress",
            set_slug,
            course_id=world.course.course_id,
        ),
        "data_export": get(world, "data_export"),
    }


def assert_redacted_entry(entry, problem_type, rows_key="test_results"):
    """The rows of one version: visible tests only, with their full detail."""
    ladder = problem_type in LADDER_TYPES
    rows = entry[rows_key]
    text = json.dumps(rows)
    assert LEAK not in text
    assert entry["hidden_tests"] == HIDDEN_COUNTS
    assert len(rows) == (2 if ladder else 3)
    for value in ("seen-2-input", "seen-4-input", "seen-4-expected", "seen-4-actual"):
        assert value in text


@pytest.mark.parametrize("problem_type", list(CODE_TYPES))
class TestStudentResults:
    def test_live_result_and_every_event(self, grader, problem_type):
        world = make_world(problem_type)
        task_id = submit_in(world)

        assert len(grader.events) > 3
        assert LEAK not in json.dumps(grader.events)
        result = completed(grader)
        # The stored task result, sent when the stream opens after the task ended.
        (returned,) = grader.returned
        assert "seen-2-input" in stream(world.user, task_id, returned)
        assert LEAK not in stream(world.user, task_id, returned)
        for entry in result["result"]["test_results"]:
            assert_redacted_entry(entry, problem_type)
            assert entry["testsPassed"] == 3
            assert entry["totalTests"] == 6
            if problem_type in LADDER_TYPES:
                assert (entry["visibleCount"], entry["lockedCount"]) == (2, 1)

    def test_every_result_endpoint(self, grader, problem_type):
        world = make_world(problem_type)
        submit_in(world)
        responses = result_responses(world)
        for name, response in responses.items():
            assert LEAK not in response.content.decode(), name

        (attempt,) = responses["history"].json()["submissions"]
        assert attempt["data"]["variations"]
        for version in attempt["data"]["variations"]:
            assert_redacted_entry(version, problem_type)
            assert (version["tests_passed"], version["total_tests"]) == (3, 6)
        for entry in attempt["type_specific"]["test_results"]:
            assert_redacted_entry(entry, problem_type)
        for entry in responses["last"].json()["results"]:
            assert_redacted_entry(entry, problem_type)
        if problem_type in LADDER_TYPES:
            assert attempt["locked_count"] == 1

    def test_a_retried_task(self, grader, problem_type):
        """A task that finds its submission already graded sends that result."""
        world = make_world(problem_type)
        submit_in(world)
        result = retried_result(Submission.objects.get())
        assert LEAK not in json.dumps(result)
        for entry in result["result"]["test_results"]:
            assert_redacted_entry(entry, problem_type)

    @pytest.mark.parametrize("identified", [False, True], ids=["demo", "prairielearn"])
    def test_embed(self, grader, settings, problem_type, identified):
        problem = CODE_TYPES[problem_type](is_active=True)
        add_tests(problem)
        if identified:
            settings.PRAIRIELEARN_EMBED_ENABLED = True
            embed = PrairieLearnEmbedFactory(problem=problem)
            user, token = pl_visitor(embed)
        else:
            embed = EmbedFactory(problem=problem)
            user, token = visitor(embed)
        client = embed_client(token)
        page = client.get(reverse("embed_problem"))
        assert page.status_code == 200
        assert LEAK not in page.content.decode()

        task_id = submit(client, problem)
        assert LEAK not in json.dumps(grader.events)
        result = completed(grader)
        assert LEAK not in stream(user, task_id, grader.returned[0])
        for entry in result["result"]["test_results"]:
            assert_redacted_entry(entry, problem_type)
        if identified:  # shown again after PrairieLearn reloads its page
            again = client.get(reverse("embed_last_submission"))
            assert again.status_code == 200
            assert LEAK not in again.content.decode()
            for entry in again.json()["submission"]["result"]["test_results"]:
                assert_redacted_entry(entry, problem_type)

    def test_output_of_a_run_that_stopped(self, grader, problem_type):
        """Its text is shared by all tests, so a visible test must not show it."""
        grader.sandbox.test_solution.side_effect = stopped
        world = make_world(problem_type)
        submit_in(world)

        assert LEAK not in json.dumps(grader.events)
        for name, response in result_responses(world).items():
            assert LEAK not in response.content.decode(), name
        entry = completed(grader)["result"]["test_results"][0]
        assert {row["error"] for row in entry["test_results"]} == {RUN_STOPPED_MESSAGE}
        assert entry["hidden_tests"] == {"passed": 0, "total": 3}
        # Stored in full, for staff.
        assert LEAK in TestExecution.objects.first().error_message

    def test_database_error_of_the_task(self, grader, problem_type):
        error = DataError("CONTEXT: JSON data, line 1: LEAK-1-input")
        world = make_world(problem_type)
        with patch(
            f"{PIPELINE}.SubmissionService._record_eipl_test_results_no_transaction",
            side_effect=error,
        ):
            task_id = submit_in(world)
        assert grader.events[-1]["type"] == "failed"
        assert LEAK not in json.dumps(grader.events)
        assert LEAK not in stream(world.user, task_id, error)

    def test_no_hidden_tests_changes_nothing(self, grader, problem_type):
        world = make_world(problem_type)
        world.problem.test_cases.update(is_hidden=False)
        submit_in(world)
        entry = completed(grader)["result"]["test_results"][0]
        assert entry["hidden_tests"] is None
        assert len(entry["test_results"]) == (
            1 if problem_type in LADDER_TYPES else len(TESTS)
        )


@pytest.mark.parametrize("problem_type", list(CODE_TYPES))
class TestStaffResults:
    @pytest.mark.parametrize("viewer", STAFF)
    def test_staff_see_hidden_tests_in_their_own_results(
        self, grader, problem_type, viewer
    ):
        world = make_world(problem_type, viewer)
        submit_in(world)
        entries = [completed(grader)["result"]["test_results"][0]]
        responses = result_responses(world)
        (attempt,) = responses["history"].json()["submissions"]
        entries.append(attempt["data"]["variations"][0])
        entries.append(attempt["type_specific"]["test_results"][0])
        entries.append(responses["last"].json()["results"][0])
        for entry in entries:
            assert entry["hidden_tests"] is None
            text = json.dumps(entry["test_results"])
            for part in ("input", "expected", "actual"):
                assert f"LEAK-1-{part}" in text
            if problem_type not in LADDER_TYPES:
                assert len(entry["test_results"]) == len(TESTS)
                assert "LEAK-3-error" in text

    @pytest.mark.parametrize("viewer", ["instructor", "ta", "admin"])
    def test_staff_see_a_students_submission_in_full(
        self, grader, problem_type, viewer
    ):
        world = make_world(problem_type)
        submit_in(world)
        submission_id = str(Submission.objects.get().submission_id)
        staff = UserProfileFactory(role="admin" if viewer == "admin" else "user").user
        client = APIClient()
        client.force_authenticate(user=staff)
        if viewer == "admin":
            url = reverse("admin_submission_detail", args=[submission_id])
        else:
            CourseInstructorFactory(
                course=world.course,
                user=staff,
                role="primary" if viewer == "instructor" else "ta",
            )
            url = reverse(
                "instructor_submission_detail",
                args=[world.course.course_id, submission_id],
            )
        response = client.get(url)
        assert response.status_code == 200
        rows = response.json()["test_results"]
        assert len(rows) % len(TESTS) == 0
        text = response.content.decode()
        for name, _, outcome in TESTS:
            assert f"{name}-input" in text
            assert f"{name}-expected" in text
            assert outcome == "pass" or f"{name}-" in text
        assert "LEAK-1-actual" in text
        assert "LEAK-3-error" in text

    def test_staff_of_another_course_are_students_here(self, grader, problem_type):
        world = make_world(problem_type)
        CourseInstructorFactory(course=CourseFactory(), user=world.user)
        submit_in(world)
        for name, response in result_responses(world).items():
            assert LEAK not in response.content.decode(), name


def crafted_course(world, role):
    """Another course, without the problem set, where the student is staff."""
    course = CourseFactory()
    CourseEnrollmentFactory(course=course, user=world.user)
    CourseInstructorFactory(course=course, user=world.user, role=role)
    return course


class TestCourseWithoutTheProblemSet:
    """The client names the course, so being staff there must not count."""

    @pytest.mark.parametrize("role", ["primary", "ta"])
    @pytest.mark.parametrize("problem_type", list(CODE_TYPES))
    def test_submission_is_refused(self, grader, problem_type, role):
        world = make_world(problem_type)
        response = world.client.post(
            reverse("submit_activity"),
            {
                "problem_slug": world.problem.slug,
                "raw_input": "def f(a):\n    return a",
                "problem_set_slug": world.problem_set.slug,
                "course_id": crafted_course(world, role).course_id,
            },
            format="json",
        )
        assert response.status_code == 400
        assert response.json()["error"] == "Problem set does not belong to this course"
        assert not Submission.objects.exists()
        assert grader.events == []

    @pytest.mark.parametrize("role", ["primary", "ta"])
    @pytest.mark.parametrize("problem_type", list(CODE_TYPES))
    def test_stored_submission_is_redacted(self, grader, problem_type, role):
        """One accepted before such submissions were refused."""
        world = make_world(problem_type)
        course = crafted_course(world, role)
        with patch.object(CourseService, "course_has_problem_set", return_value=True):
            submit(
                world.client,
                world.problem,
                problem_set_slug=world.problem_set.slug,
                course_id=course.course_id,
            )
        submission = Submission.objects.get()
        assert submission.course == course

        live = json.dumps(retried_result(submission))
        assert "seen-2-input" in live
        assert LEAK not in live
        slug = world.problem.slug
        for name in ("submission_history", "last_submission"):
            response = get(world, name, slug)
            assert "seen-2-input" in response.content.decode()
            assert LEAK not in response.content.decode(), name

    @pytest.mark.parametrize("identified", [False, True], ids=["demo", "prairielearn"])
    @pytest.mark.parametrize("role", ["primary", "ta"])
    def test_embed_visitor_cannot_name_a_course(
        self, grader, settings, identified, role
    ):
        problem = DebugFixProblemFactory(is_active=True)
        add_tests(problem)
        if identified:
            settings.PRAIRIELEARN_EMBED_ENABLED = True
            embed = PrairieLearnEmbedFactory(problem=problem)
            user, token = pl_visitor(embed)
        else:
            embed = EmbedFactory(problem=problem)
            user, token = visitor(embed)
        course = crafted_course(SimpleNamespace(user=user), role)
        response = embed_client(token).post(
            reverse("submit_activity"),
            {
                "problem_slug": problem.slug,
                "raw_input": "def f(a):\n    return a",
                "course_id": course.course_id,
            },
            format="json",
        )
        assert response.status_code == 400, response.content
        assert "course_id is not allowed" in response.json()["error"]
        assert not Submission.objects.exists()
        # Without a course the visitor is a student.
        submit(embed_client(token), problem)
        assert "seen-2-input" in json.dumps(completed(grader))
        assert LEAK not in json.dumps(grader.events)


class TestErrorText:
    def test_failure_in_the_batch_stream(self):
        world = make_world("eipl")
        cache.set(submission_context_key("task-1"), {"user_id": world.user.id}, 60)
        failed = MagicMock(status="FAILURE")
        failed.ready.return_value = True
        failed.successful.return_value = False
        failed.info = DataError("CONTEXT: JSON data, line 1: LEAK-1-input")
        token = AuthenticationService.create_sse_session(world.user)
        with (
            patch.object(sse, "AsyncResult", return_value=failed),
            patch.object(sse.redis, "Redis"),
            patch.object(sse, "pubsub_messages", return_value=[None]),
        ):
            response = Client().get(
                reverse("task_batch_stream"),
                {"sse_token": token, "task_ids": "task-1"},
            )
            assert response.status_code == 200
            sent = b"".join(response.streaming_content).decode()
        assert '"error"' in sent
        assert LEAK not in sent

    def test_progress_of_a_version_whose_test_run_raised(self, grader):
        world = make_world("eipl")
        with patch(
            f"{PIPELINE}.test_variation_helper",
            side_effect=RuntimeError("could not run LEAK-1-input"),
        ):
            submit_in(world)
        assert "Testing failed" in json.dumps(grader.events)
        assert LEAK not in json.dumps(grader.events)

    @pytest.mark.parametrize("problem_type", list(CODE_TYPES))
    def test_code_that_does_not_load_shows_its_traceback(self, grader, problem_type):
        traceback = (
            'Traceback (most recent call last):\n  File "<string>", line 5, '
            "in <module>\nNameError: name 'x' is not defined"
        )

        def not_loaded(code, function_name, test_cases, **kwargs):
            output = f"hello\n{traceback}"
            return test_grading.failed_run(
                test_cases,
                function_name,
                error=output,
                row_error=output,
                row_error_type=test_grading.RUN_STOPPED_ERROR_TYPE,
            )

        grader.sandbox.test_solution.side_effect = not_loaded
        submit_in(make_world(problem_type))
        entry = completed(grader)["result"]["test_results"][0]
        assert {row["error"] for row in entry["test_results"]} == {traceback}


class TestOtherShapes:
    def test_history_without_versions(self):
        """Older rows hang on the submission itself."""
        world = make_world("probeable_code")
        submission = SubmissionFactory(
            user=world.user, problem=world.problem, submission_type="probeable_code"
        )
        for order, test_case in enumerate(world.problem.test_cases.order_by("order")):
            name, _, outcome = TESTS[order]
            TestExecutionFactory(
                submission=submission,
                test_case=test_case,
                execution_order=order,
                passed=outcome == "pass",
                input_values=[f"{name}-input"],
                expected_output=f"{name}-expected",
                actual_output=f"{name}-actual",
            )
        response = get(world, "submission_history", world.problem.slug)
        assert LEAK not in response.content.decode()
        (attempt,) = response.json()["submissions"]
        assert attempt["data"]["hidden_tests"] == HIDDEN_COUNTS
        assert [row["passed"] for row in attempt["data"]["test_results"]] == [
            True,
            False,
        ]
        assert attempt["locked_count"] == 1

    @pytest.mark.parametrize("problem_type", list(CODE_TYPES))
    def test_only_hidden_tests(self, problem_type):
        """No rows and no placeholder rows: the counts say it all."""
        world = make_world(problem_type)
        submission = SubmissionFactory(
            user=world.user, problem=world.problem, submission_type=problem_type
        )
        version = CodeVariationFactory(
            submission=submission, tests_passed=0, tests_total=1
        )
        TestExecutionFactory(
            submission=submission,
            code_variation=version,
            test_case=world.problem.test_cases.filter(is_hidden=True).first(),
            passed=False,
            input_values=["LEAK-1-input"],
        )
        history = get(world, "submission_history", world.problem.slug)
        last = get(world, "last_submission", world.problem.slug)
        assert LEAK not in history.content.decode() + last.content.decode()
        (attempt,) = history.json()["submissions"]
        for entry in (attempt["data"]["variations"][0], last.json()["results"][0]):
            assert entry["test_results"] == []
            assert entry["hidden_tests"] == {"passed": 0, "total": 1}

    def test_history_does_not_query_per_test(self, django_assert_max_num_queries):
        world = make_world("debug_fix")
        submission = SubmissionFactory(
            user=world.user, problem=world.problem, submission_type="debug_fix"
        )
        version = CodeVariationFactory(submission=submission)
        for test_case in world.problem.test_cases.all():
            TestExecutionFactory(
                submission=submission, code_variation=version, test_case=test_case
            )
        with django_assert_max_num_queries(20) as few:
            get(world, "submission_history", world.problem.slug)
        for test_case in list(world.problem.test_cases.all()) * 5:
            TestExecutionFactory(
                submission=submission, code_variation=version, test_case=test_case
            )
        with django_assert_max_num_queries(len(few)):
            get(world, "submission_history", world.problem.slug)


@pytest.mark.parametrize("problem_type", list(ALL_TYPES))
class TestProblemPayload:
    def test_hidden_tests_are_not_in_the_problem(self, problem_type):
        world = make_world(problem_type)
        set_slug, course_id = world.problem_set.slug, world.course.course_id
        for name, args in {
            "problem_list": [],
            "problem_detail": [world.problem.slug],
            "problem_set_list": [],
            "problem_set_detail": [set_slug],
            "student_course_detail": [course_id],
            "student_course_progress": [course_id],
        }.items():
            assert LEAK not in get(world, name, *args).content.decode(), name
        (sent,) = get(world, "problem_set_detail", set_slug).json()["problems"]
        assert len(sent["test_cases"]) == 3
        assert sent["test_case_count"] == 6

    def test_nor_in_the_embed(self, settings, problem_type):
        settings.DEMO_EMBED_ENABLED = True
        problem = ALL_TYPES[problem_type](is_active=True)
        add_tests(problem)
        _, token = visitor(EmbedFactory(problem=problem))
        response = embed_client(token).get(reverse("embed_problem"))
        assert response.status_code == 200
        assert "seen-2-input" in response.content.decode()
        assert LEAK not in response.content.decode()


@pytest.mark.parametrize("problem_type", ["mcq", "refute"])
def test_types_without_test_cases_never_send_one(problem_type):
    """MCQ and Refute run no tests: ones left on the problem stay unseen."""
    world = make_world(problem_type)
    raw_input = {"mcq": "a", "refute": '{"x": 1}'}[problem_type]
    response = world.client.post(
        reverse("submit_activity"),
        {
            "problem_slug": world.problem.slug,
            "raw_input": raw_input,
            "problem_set_slug": world.problem_set.slug,
            "course_id": world.course.course_id,
        },
        format="json",
    )
    assert response.status_code == 200, response.content
    assert LEAK not in response.content.decode()
    for name, sent in result_responses(world).items():
        assert LEAK not in sent.content.decode(), name


@pytest.mark.parametrize("problem_type", ["eipl", "prompt", "probeable_spec"])
def test_the_llm_is_not_given_the_tests(grader, problem_type):
    """It cannot quote what it never saw, in its code or its feedback."""
    grader.sandbox.test_solution.side_effect = all_pass  # reaches segmentation
    world = make_world(problem_type)
    world.problem.segmentation_config = {"enabled": True}
    world.problem.save()
    original = _MockCompletions.create
    with patch.object(
        _MockCompletions, "create", autospec=True, side_effect=original
    ) as llm:
        submit_in(world)
    requests = [call.kwargs["messages"] for call in llm.call_args_list]
    assert len(requests) == 2  # the code, then the segment analysis
    assert LEAK not in str(requests)


def test_data_export_service_has_no_test_rows(grader):
    world = make_world("eipl")
    submit_in(world)
    exported = json.dumps(DataExportService.export_user_data(world.user), default=str)
    assert "submission_id" in exported
    assert "seen-2-input" not in exported
    assert LEAK not in exported
