"""Grades of LTI embeds: from a graded submission to the platform's gradebook,
what happens when the platform does not take one, and what people are told.

``lti_platform`` (tests/lti_platform.py) stands in for the platform: it checks
the signed request for a token against Purplex's published key, takes a score
only with the token it gave, and fails the test when a score is not dated
later than the one before.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.db import DatabaseError, connection
from django.utils import timezone
from rest_framework.test import APIClient

from purplex.embed.models import LtiGrade, LtiGradeStatus, LtiLaunch
from purplex.embed.repositories import LtiRepository
from purplex.embed.services import lti_grade_service, lti_http
from purplex.embed.services.lti_http import PlatformResponse, PlatformUnavailable
from purplex.embed.tasks import send_due_lti_grades, send_lti_grades
from purplex.problems_app.handlers import get_registered_types
from purplex.problems_app.models import UserProgress
from purplex.problems_app.services.progress_service import ProgressService
from purplex.submissions.models import Submission
from purplex.users_app.services.data_deletion_service import DataDeletionService
from purplex.users_app.services.data_export_service import DataExportService
from tests.embed_helpers import embed_client, visitor
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    EmbedFactory,
    LtiAccountFactory,
    LtiDeploymentFactory,
    LtiGradeFactory,
    LtiLaunchFactory,
    LtiSubmissionFactory,
    McqProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetFactory,
    PromptProblemFactory,
    RefuteProblemFactory,
    SubmissionFactory,
    TestCaseFactory,
    UserFactory,
    UserProfileFactory,
)
from tests.lti_platform import COLUMN_URL, INSTRUCTOR, answer

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

GRADE_URL = "/api/embed/lti/grade/"
CONSENT_URL = "/api/embed/consent/"
SUBMIT_URL = "/api/submit/"
CANVAS_SUBMISSION = "https://canvas.instructure.com/lti/submission"
WRONG_CODE = "def f(*args):\n    return None"
DESCRIPTION = "It returns twice the number it is given."


@pytest.fixture
def embed(lti_platform):
    return lti_platform.embed()


@pytest.fixture
def commit(django_capture_on_commit_callbacks, settings) -> Callable:
    """Runs what waits for a commit when its block ends, as the database
    would (a test runs in one transaction that never commits), and Celery
    tasks at once."""
    settings.CELERY_TASK_ALWAYS_EAGER = True
    return lambda: django_capture_on_commit_callbacks(execute=True)


def given(platform) -> list[int]:
    """The scores the platform was sent, in order."""
    return [score.given for score in platform.scores]


def graded(launch, score: int, **fields) -> Submission:
    """A graded submission made in ``launch``, as the pipelines leave it."""
    submission = SubmissionFactory(
        user=launch.account.user,
        problem=launch.embed.problem,
        problem_set=launch.embed.problem_set,
        **{
            "submission_type": "debug_fix",
            "execution_status": "completed",
            "score": score,
            "is_correct": score == 100,
            **fields,
        },
    )
    LtiSubmissionFactory(launch=launch, submission=submission)
    return submission


def due_ids(platform, limit: int = 10) -> list[int]:
    return LtiRepository.get_due_grade_ids(platform.registration.id, limit)


def due_grade(launch, **fields) -> LtiGrade:
    return LtiGradeFactory(
        account=launch.account, lineitem_url=launch.lineitem_url, **fields
    )


@pytest.fixture
def launch(lti_platform, embed) -> LtiLaunch:
    """A learner's launch of ``embed``."""
    lti_platform.visitor(embed)
    return LtiLaunch.objects.get()


# ─── Every activity type, from the launch to the gradebook ─────────────────


@dataclass(frozen=True)
class Activity:
    factory: type
    wrong: str
    right: str
    inputs: list | None = None
    expected: object = None


ACTIVITIES = {
    "debug_fix": Activity(
        DebugFixProblemFactory,
        WRONG_CODE,
        "def add(a, b):\n    return a + b",
        [1, 2],
        3,
    ),
    "eipl": Activity(EiplProblemFactory, "It adds two numbers.", DESCRIPTION, [2], 4),
    "prompt": Activity(
        PromptProblemFactory, "It adds two numbers.", DESCRIPTION, [], "result"
    ),
    "probeable_code": Activity(
        ProbeableCodeProblemFactory,
        WRONG_CODE,
        "def mystery(x):\n    return x * 2",
        [2],
        4,
    ),
    "probeable_spec": Activity(
        ProbeableSpecProblemFactory,
        "It adds two numbers.",
        "It squares its input.",
        [3],
        9,
    ),
    "mcq": Activity(McqProblemFactory, "a", "b"),
    "refute": Activity(RefuteProblemFactory, '{"x": 5}', '{"x": -5}'),
}


def test_every_activity_type_is_covered():
    assert set(ACTIVITIES) == set(get_registered_types())


def submit(client, embed, raw_input):
    response = client.post(
        SUBMIT_URL,
        {"problem_slug": embed.problem.slug, "raw_input": raw_input},
        format="json",
    )
    assert response.status_code in (200, 202), response.data
    return response


@pytest.mark.parametrize("problem_type", sorted(get_registered_types()))
def test_from_a_launch_to_the_gradebook(
    lti_platform, eager_pipelines, commit, problem_type
):
    activity = ACTIVITIES[problem_type]
    problem = activity.factory(is_active=True)
    if activity.inputs is not None:
        TestCaseFactory(
            problem=problem, inputs=activity.inputs, expected_output=activity.expected
        )
    embed = lti_platform.embed(problem=problem)
    _, token = lti_platform.visitor(embed)
    client = embed_client(token)
    consent = {"ai_processing": True, "research_use": False}
    assert client.post(CONSENT_URL, consent, format="json").status_code == 201
    assert client.get(GRADE_URL).data == {"state": "none", "score": None}

    eager_pipelines.sandbox.correct = False
    with commit():
        submit(client, embed, activity.wrong)
    # A first 0 is sent: the course site then shows that work was handed in.
    assert given(lti_platform) == [0]
    assert client.get(GRADE_URL).data == {"state": "sent", "score": 0}

    eager_pipelines.sandbox.correct = True
    with commit():
        submit(client, embed, activity.right)
    assert given(lti_platform) == [0, 100]
    assert client.get(GRADE_URL).data == {"state": "sent", "score": 100}

    sent = lti_platform.scores[-1]
    assert sent.url == f"{COLUMN_URL}/scores"
    assert sent.body["userId"] == "sub-ada"
    assert sent.body["scoreMaximum"] == 100
    assert len(lti_platform.access_tokens) == 1

    # Worse work afterwards changes nothing, and nothing is sent for it.
    eager_pipelines.sandbox.correct = False
    with commit():
        submit(client, embed, activity.wrong)
    assert given(lti_platform) == [0, 100]
    assert LtiGrade.objects.get().status == LtiGradeStatus.SENT


def test_an_explanation_that_works_line_by_line_counts_half(
    lti_platform, eager_pipelines, commit
):
    """Its score is stored as 100 and then lowered to 50 in the same
    transaction: only what the student is shown is sent."""
    problem = EiplProblemFactory(is_active=True)
    TestCaseFactory(problem=problem, inputs=[2], expected_output=4)
    embed = lti_platform.embed(problem=problem)
    user, token = lti_platform.visitor(embed)
    client = embed_client(token)
    client.post(
        CONSENT_URL, {"ai_processing": True, "research_use": False}, format="json"
    )
    too_detailed = {
        "success": True,
        "segments": [{"id": i, "text": "a line", "code_lines": [i]} for i in (1, 2, 3)],
        "segment_count": 3,
        "comprehension_level": "multi_structural",
        "feedback": "Describe what it is for.",
        "passed": False,
    }
    with (
        patch(
            "purplex.problems_app.tasks.pipeline.segment_prompt_helper",
            return_value=too_detailed,
        ),
        commit(),
    ):
        submit(client, embed, DESCRIPTION)
    assert Submission.objects.get(user=user).score == 50
    # What made the score come from the submissions and not from here.
    assert UserProgress.objects.get(user=user).best_score == 100
    assert given(lti_platform) == [50]


@pytest.mark.parametrize(("reveal", "sent"), [(False, 0), (True, 50)])
def test_a_partly_right_choice_gives_no_more_away_than_the_page(
    lti_platform, commit, reveal, sent
):
    problem = McqProblemFactory(
        is_active=True,
        allow_multiple=True,
        options=[
            {"id": "a", "text": "A", "is_correct": True},
            {"id": "b", "text": "B", "is_correct": True},
            {"id": "c", "text": "C", "is_correct": False},
        ],
    )
    embed = lti_platform.embed(
        problem=problem,
        problem_set=ProblemSetFactory(reveal_mcq_answers=reveal),
    )
    user, token = lti_platform.visitor(embed)
    with commit():
        submit(embed_client(token), embed, '["a"]')
    assert Submission.objects.get(user=user).score == 50
    assert given(lti_platform) == [sent]


# ─── Which score ───────────────────────────────────────────────────────────


class TestBestScore:
    def test_the_best_of_all_launches_of_the_column(self, lti_platform, embed, launch):
        graded(launch, 40)
        lti_platform.visitor(embed)
        graded(LtiLaunch.objects.latest("id"), 70)
        # Installed anew, the tool gets another deployment and link.
        lti_platform.deployment = LtiDeploymentFactory(
            registration=lti_platform.registration
        )
        lti_platform.visitor(embed)
        latest = LtiLaunch.objects.latest("id")
        assert latest.resource_link_id != launch.resource_link_id
        graded(latest, 10)
        lti_grade_service.send_grade(due_grade(latest).id)
        assert given(lti_platform) == [70]

    @pytest.mark.parametrize(
        "address",
        [
            COLUMN_URL.replace("canvas.example.edu", "learn.example.edu"),
            f"{COLUMN_URL}/",
        ],
        ids=["the school's new domain", "a slash"],
    )
    def test_a_column_whose_address_changes_keeps_its_grade(
        self, lti_platform, embed, launch, commit, address
    ):
        registration = lti_platform.registration
        registration.allowed_origins += "\nhttps://learn.example.edu"
        registration.save()
        with commit():
            ProgressService.process_submission(graded(launch, 80))
        _, token = lti_platform.visitor(
            embed, ags={"scope": lti_platform_scope(), "lineitem": address}
        )
        shown = embed_client(token).get(GRADE_URL).data
        assert shown == {"state": "sent", "score": 80}
        latest = LtiLaunch.objects.latest("id")
        for score in (40, 90):
            with commit():
                ProgressService.process_submission(graded(latest, score))
        assert given(lti_platform) == [80, 90]
        better = lti_platform.scores[1]
        assert better.url == f"{address.rstrip('/')}/scores"
        assert better.body[CANVAS_SUBMISSION] == {"new_submission": False}
        assert LtiGrade.objects.get().lineitem_url == address

    def test_other_work_does_not_count(self, lti_platform, embed, launch):
        graded(launch, 20)
        # Not finished; as an instructor; for another column; of somebody else;
        # outside any launch.
        graded(launch, 90, execution_status="failed")
        for changes in (
            {"roles": [INSTRUCTOR]},
            {"ags": {"scope": lti_platform_scope(), "lineitem": f"{COLUMN_URL}0"}},
            {"ags": {"scope": lti_platform_scope(), "lineitem": f"{COLUMN_URL}?id=7"}},
            {"sub": "sub-bob"},
        ):
            lti_platform.visitor(embed, **changes)
            graded(LtiLaunch.objects.latest("id"), 100)
        SubmissionFactory(
            user=launch.account.user,
            problem=embed.problem,
            problem_set=embed.problem_set,
            execution_status="completed",
            score=100,
        )
        lti_grade_service.send_grade(due_grade(launch).id)
        assert given(lti_platform) == [20]

    def test_it_never_goes_down_even_when_work_is_gone(self, lti_platform, launch):
        best = graded(launch, 80)
        grade = due_grade(launch)
        lti_grade_service.send_grade(grade.id)
        best.delete()
        graded(launch, 30)
        lti_grade_service.resend([grade.id])
        lti_grade_service.send_grade(grade.id)
        assert given(lti_platform) == [80, 80]

    def test_no_work_at_all_is_not_sent(self, lti_platform, launch):
        grade = due_grade(launch)
        lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert lti_platform.scores == []
        assert grade.status == LtiGradeStatus.FAILED
        assert "no graded work" in grade.last_error


def lti_platform_scope() -> list[str]:
    return ["https://purl.imsglobal.org/spec/lti-ags/scope/score"]


class TestCanvasAttempts:
    def test_only_the_first_score_is_an_attempt(self, lti_platform, launch):
        first = graded(launch, 0)
        grade = due_grade(launch)
        lti_grade_service.send_grade(grade.id)
        graded(launch, 100)
        LtiRepository.mark_grade_due(launch.account_id, launch.lineitem_url)
        lti_grade_service.send_grade(grade.id)
        one, two = (score.body for score in lti_platform.scores)
        dated = first.submitted_at.isoformat(timespec="milliseconds")
        assert one["submission"]["submittedAt"] == dated.replace("+00:00", "Z")
        assert CANVAS_SUBMISSION not in one
        assert two[CANVAS_SUBMISSION] == {"new_submission": False}
        assert "submission" not in two

    def test_a_first_score_whose_answer_was_lost_is_the_same_attempt(
        self, lti_platform, launch
    ):
        graded(launch, 0)
        grade = due_grade(launch)
        lti_platform.score_answers = [PlatformUnavailable("ReadTimeout")]
        lti_grade_service.send_grade(grade.id)
        graded(launch, 100)
        LtiRepository.mark_grade_due(launch.account_id, launch.lineitem_url)
        lti_grade_service.send_grade(grade.id)
        one, two = (score.body for score in lti_platform.scores)
        assert one["submission"] == two["submission"]
        assert given(lti_platform) == [0, 100]

    @pytest.mark.parametrize("platform", [None, {"product_family_code": "moodle"}, 5])
    def test_other_platforms_get_the_plain_score(self, lti_platform, embed, platform):
        lti_platform.visitor(embed, tool_platform=platform)
        launch = LtiLaunch.objects.get()
        graded(launch, 100)
        lti_grade_service.send_grade(due_grade(launch).id)
        assert lti_platform.scores[0].body.keys() == {
            "userId",
            "scoreGiven",
            "scoreMaximum",
            "activityProgress",
            "gradingProgress",
            "timestamp",
        }


# ─── What is not sent ──────────────────────────────────────────────────────


class TestNotSent:
    @pytest.mark.parametrize(
        ("changes", "state"),
        [
            ({"roles": [INSTRUCTOR]}, "preview"),
            ({"ags": None}, "unavailable"),
            ({"ags": {"scope": [], "lineitem": COLUMN_URL}}, "unavailable"),
            ({"ags": {"scope": lti_platform_scope()}}, "unavailable"),
        ],
        ids=["instructor", "no gradebook", "no score scope", "no column"],
    )
    def test_a_launch_that_is_not_for_a_grade(
        self, lti_platform, embed, commit, changes, state
    ):
        _, token = lti_platform.visitor(embed, **changes)
        with commit():
            ProgressService.process_submission(graded(LtiLaunch.objects.get(), 100))
        assert not LtiGrade.objects.exists()
        assert lti_platform.scores == []
        shown = embed_client(token).get(GRADE_URL)
        assert shown.data == {"state": state, "score": None}

    def test_work_outside_lti_embeds_is_left_alone(self, lti_platform, commit):
        with commit() as callbacks:
            ProgressService.process_submission(
                SubmissionFactory(execution_status="completed", score=100)
            )
        assert callbacks == []
        assert not LtiGrade.objects.exists()

    @pytest.mark.parametrize("flag", ["DEMO_EMBED_ENABLED", "LTI_EMBED_ENABLED"])
    def test_switched_off(self, lti_platform, launch, settings, commit, flag):
        submission = graded(launch, 100)
        waiting = due_grade(launch)
        setattr(settings, flag, False)
        with commit():
            ProgressService.process_submission(submission)
            send_due_lti_grades()
            send_lti_grades(waiting.account.registration_id)
        assert lti_platform.scores == []
        # It is still there for when it is switched on again.
        setattr(settings, flag, True)
        with commit():
            send_due_lti_grades()
        assert given(lti_platform) == [100]

    def test_an_inactive_registration_is_asked_nothing(self, lti_platform, launch):
        graded(launch, 100)
        grade = due_grade(launch)
        lti_platform.registration.active = False
        lti_platform.registration.save()
        lti_platform.requests.clear()
        lti_grade_service.send_grade(grade.id)
        assert due_ids(lti_platform) == []
        assert LtiRepository.get_registrations_with_due_grades() == []
        assert lti_platform.requests == []

    def test_an_address_outside_the_platform_is_never_called(self, lti_platform, embed):
        column = "https://evil.example.com/api/lti/courses/1/line_items/2"
        lti_platform.visitor(
            embed, ags={"scope": lti_platform_scope(), "lineitem": column}
        )
        launch = LtiLaunch.objects.get()
        graded(launch, 100)
        grade = due_grade(launch)
        lti_platform.requests.clear()
        lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert grade.status == LtiGradeStatus.FAILED
        assert "not on an origin" in grade.last_error
        assert all("evil" not in url for _, url in lti_platform.requests)


# ─── When the platform does not take it ────────────────────────────────────


def refused(message: str) -> dict:
    return {"errors": {"type": "error", "message": message}}


class TestRefusals:
    @pytest.fixture
    def grade(self, launch) -> LtiGrade:
        graded(launch, 60)
        return due_grade(launch)

    @pytest.mark.parametrize(
        ("score_answers", "token_answers", "reason"),
        [
            ([answer(429)], [], "429"),
            ([answer(403, "403 Forbidden (Rate Limit Exceeded)")], [], "Rate Limit"),
            ([answer(500, refused("Oops"))], [], "500 Oops"),
            ([answer(503, "<html>Down for maintenance</html>")], [], "503"),
            ([answer(408)], [], "408"),
            # Canvas, while the assignment is not published.
            (
                [answer(422, refused("This assignment is still unpublished"))],
                [],
                "422 This assignment is still unpublished",
            ),
            ([PlatformUnavailable("ReadTimeout")], [], "ReadTimeout"),
            # Canvas while the developer key is off: twice, the second time
            # with a new token.
            (
                [answer(401, refused("Invalid Developer Key"))] * 2,
                [],
                "Invalid Developer Key",
            ),
            ([], [answer(400, {"error": "invalid_client"})], "invalid_client"),
            ([], [answer(503)], "503"),
            ([], [PlatformUnavailable("ConnectTimeout")], "ConnectTimeout"),
            ([], [answer(200, "not JSON")], "not JSON"),
        ],
    )
    def test_refused_for_now_is_tried_again(
        self, lti_platform, grade, score_answers, token_answers, reason
    ):
        lti_platform.score_answers = list(score_answers)
        lti_platform.token_answers = list(token_answers)
        lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert grade.status == LtiGradeStatus.RETRY
        assert reason in grade.last_error
        assert grade.posted_score is None
        assert grade.claimed_until is None
        wait = grade.next_attempt_at - timezone.now()
        assert timedelta(0) < wait <= timedelta(minutes=1)
        # Not before its time.
        assert due_ids(lti_platform) == []

        sent_before = len(lti_platform.scores)
        LtiGrade.objects.update(next_attempt_at=timezone.now())
        lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert grade.status == LtiGradeStatus.SENT
        assert (grade.posted_score, grade.attempts, grade.last_error) == (60, 0, "")
        assert len(lti_platform.scores) == sent_before + 1

    @pytest.mark.parametrize(
        ("status", "body", "reason"),
        [
            (400, refused("Bad timestamp"), "400 Bad timestamp"),
            (403, "Forbidden", "403 Forbidden"),
            (404, refused("Not found"), "404 Not found"),
            (412, refused("No permission"), "412 No permission"),
            (422, refused("This course has concluded"), "422 This course has"),
            # Redirects are not followed.
            (302, "", "302"),
        ],
    )
    def test_refused_for_good_is_not(
        self, lti_platform, launch, grade, commit, status, body, reason
    ):
        lti_platform.score_answers = [answer(status, body)]
        lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert grade.status == LtiGradeStatus.FAILED
        assert reason in grade.last_error
        assert grade.next_attempt_at is None
        assert due_ids(lti_platform) == []

        # The person's next submission has it sent, whatever its score.
        with commit():
            ProgressService.process_submission(graded(launch, 10))
        grade.refresh_from_db()
        assert (grade.status, grade.posted_score) == (LtiGradeStatus.SENT, 60)

    def test_a_reason_the_database_cannot_store_is_no_reason_to_go_on(
        self, lti_platform, grade
    ):
        # Half of a surrogate pair: an emoji cut in two.
        body = b'{"errors": {"message": "Name \\ud83d is wrong"}}'
        lti_platform.score_answers = [PlatformResponse(422, body)]
        lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert grade.status == LtiGradeStatus.FAILED
        assert grade.last_error == "Score refused: 422 Name ? is wrong"

    def test_tries_that_break_off_count_too(self, lti_platform, grade):
        with patch.object(LtiRepository, "lock_grade", side_effect=DatabaseError):
            for _ in range(lti_grade_service.MAX_ATTEMPTS):
                LtiGrade.objects.update(claimed_until=None)
                with pytest.raises(DatabaseError):
                    lti_grade_service.send_grade(grade.id)
        sent = len(lti_platform.scores)
        assert sent == lti_grade_service.MAX_ATTEMPTS
        LtiGrade.objects.update(claimed_until=None)
        lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert (grade.status, grade.next_attempt_at) == (LtiGradeStatus.FAILED, None)
        assert "broke off" in grade.last_error
        assert len(lti_platform.scores) == sent

    def test_a_token_that_stopped_working_is_replaced_at_once(
        self, lti_platform, launch, grade
    ):
        lti_grade_service.send_grade(grade.id)
        lti_platform.access_tokens.append("another, so that the kept one is refused")
        graded(launch, 90)
        LtiRepository.mark_grade_due(launch.account_id, launch.lineitem_url)
        lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert (grade.status, grade.posted_score) == (LtiGradeStatus.SENT, 90)

    def test_without_a_tool_key_it_waits(self, lti_platform, grade, settings):
        settings.LTI_TOOL_PRIVATE_KEY = ""
        lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert grade.status == LtiGradeStatus.RETRY
        assert "LTI_TOOL_PRIVATE_KEY" in grade.last_error

    def test_a_bug_or_a_cache_that_is_down_costs_no_grade(self, lti_platform, grade):
        with patch(
            "purplex.embed.services.lti_ags.cache.get", side_effect=ConnectionError
        ):
            lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert grade.status == LtiGradeStatus.RETRY
        assert grade.last_error == "Internal error, see the log"

    def test_it_waits_longer_each_time_and_gives_up_after_a_week(
        self, lti_platform, grade
    ):
        waited = []
        for _ in range(lti_grade_service.MAX_ATTEMPTS):
            lti_platform.score_answers = [answer(503)]
            LtiGrade.objects.update(next_attempt_at=timezone.now())
            lti_grade_service.send_grade(grade.id)
            grade.refresh_from_db()
            if grade.next_attempt_at:
                waited.append(round((grade.next_attempt_at - timezone.now()) / MINUTE))
        assert waited[:8] == [1, 5, 15, 60, 180, 360, 720, 720]
        assert waited == sorted(waited)
        assert 6 <= sum(waited) / (24 * 60) <= 8
        assert grade.status == LtiGradeStatus.FAILED
        assert "503" in grade.last_error


MINUTE = timedelta(minutes=1)


# ─── The outbox ────────────────────────────────────────────────────────────


class TestOutbox:
    def test_nothing_is_sent_before_the_commit(self, lti_platform, launch, commit):
        with commit():
            ProgressService.process_submission(graded(launch, 100))
            assert LtiGrade.objects.get().status == LtiGradeStatus.PENDING
            assert lti_platform.scores == []
        assert given(lti_platform) == [100]

    def test_with_the_broker_down_the_sweeper_sends_it(
        self, lti_platform, launch, commit
    ):
        with (
            patch.object(send_lti_grades, "delay", side_effect=ConnectionError),
            commit(),
        ):
            ProgressService.process_submission(graded(launch, 100))
        assert LtiGrade.objects.get().status == LtiGradeStatus.PENDING
        with commit():
            send_due_lti_grades()
        assert given(lti_platform) == [100]
        with commit():
            send_due_lti_grades()
        assert given(lti_platform) == [100]

    def test_a_database_error_in_it_does_not_undo_the_grading(
        self, lti_platform, launch, logs
    ):
        def broken(*args):
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM no_such_table")

        submission = graded(launch, 100)
        with patch.object(LtiRepository, "mark_grade_due", side_effect=broken):
            progress = ProgressService.process_submission(submission)
        # The transaction still works.
        progress.refresh_from_db()
        assert progress.best_score == 100
        assert "LTI grade not queued" in logs.text

    def test_it_never_raises(self, lti_platform, launch):
        with patch.object(
            LtiRepository, "get_launch_of_submission", side_effect=DatabaseError
        ):
            lti_grade_service.queue_grade_best_effort(graded(launch, 100))

    def test_two_senders_do_not_send_it_twice(self, lti_platform, launch):
        graded(launch, 100)
        grade = due_grade(launch)
        # While the first waits for the platform, the second comes along.
        lti_platform.on_score = lambda _: lti_grade_service.send_grade(grade.id)
        lti_grade_service.send_grade(grade.id)
        assert given(lti_platform) == [100]

    def test_a_better_score_during_a_send_is_sent_next(self, lti_platform, launch):
        graded(launch, 50)
        grade = due_grade(launch)

        def meanwhile(score):
            if score.given == 50:
                ProgressService.process_submission(graded(launch, 100))
                # Its own task finds the grade taken.
                lti_grade_service.send_grade(grade.id)

        lti_platform.on_score = meanwhile
        lti_grade_service.send_grade(grade.id)
        assert given(lti_platform) == [50, 100]
        grade.refresh_from_db()
        assert (grade.status, grade.posted_score) == (LtiGradeStatus.SENT, 100)

    @pytest.mark.parametrize("status", [422, 503])
    def test_a_better_score_during_a_send_that_fails_is_sent_next(
        self, lti_platform, launch, status
    ):
        graded(launch, 50)
        grade = due_grade(launch)

        def meanwhile(score):
            if score.given == 50:
                ProgressService.process_submission(graded(launch, 100))
                lti_platform.score_answers = [answer(status, refused("Not this one"))]

        lti_platform.on_score = meanwhile
        lti_grade_service.send_grade(grade.id)
        assert given(lti_platform) == [50, 100]
        grade.refresh_from_db()
        assert (grade.status, grade.posted_score) == (LtiGradeStatus.SENT, 100)

    def test_resending_during_a_send_that_fails(self, lti_platform, launch):
        graded(launch, 50)
        grade = due_grade(launch)

        def meanwhile(_):
            lti_platform.on_score = lambda _: None
            lti_grade_service.resend([grade.id])
            lti_platform.score_answers = [answer(404)]

        lti_platform.on_score = meanwhile
        lti_grade_service.send_grade(grade.id)
        grade.refresh_from_db()
        assert (grade.status, grade.last_error) == (LtiGradeStatus.SENT, "")

    def test_a_sender_that_died_holds_it_for_three_minutes_only(
        self, lti_platform, launch
    ):
        graded(launch, 100)
        grade = due_grade(launch)
        assert LtiRepository.claim_grade(grade.id, lti_grade_service.CLAIM_FOR)
        assert due_ids(lti_platform) == []
        assert LtiRepository.claim_grade(grade.id, lti_grade_service.CLAIM_FOR) is None
        LtiGrade.objects.update(claimed_until=timezone.now())
        assert due_ids(lti_platform) == [grade.id]
        lti_grade_service.send_grade(grade.id)
        assert given(lti_platform) == [100]

    def test_a_sender_that_took_too_long_does_not_have_the_last_word(
        self, lti_platform, launch
    ):
        graded(launch, 50)
        grade = due_grade(launch)

        def meanwhile(score):
            if score.given == 50:
                LtiGrade.objects.update(claimed_until=timezone.now())
                graded(launch, 100)
                lti_grade_service.send_grade(grade.id)
                # The platform has a later score than the first one by now.
                lti_platform.score_answers = [answer(400, refused("Too old"))]

        lti_platform.on_score = meanwhile
        lti_grade_service.send_grade(grade.id)
        assert given(lti_platform) == [50, 100]
        grade.refresh_from_db()
        assert (grade.status, grade.posted_score) == (LtiGradeStatus.SENT, 100)
        assert grade.last_error == ""

    def test_the_longest_waiting_go_first(self, lti_platform):
        now = timezone.now()
        account = LtiAccountFactory(registration=lti_platform.registration)
        LtiGradeFactory(account=account, next_attempt_at=now + timedelta(hours=1))
        ids = [
            LtiGradeFactory(account=account, next_attempt_at=now - age * MINUTE).id
            for age in (1, 3, 2)
        ]
        other = LtiGradeFactory(next_attempt_at=now - timedelta(hours=1))
        assert due_ids(lti_platform, 2) == [ids[1], ids[2]]
        assert sorted(LtiRepository.get_registrations_with_due_grades()) == sorted(
            [lti_platform.registration.id, other.account.registration_id]
        )

    def test_every_score_is_dated_later_even_when_the_clock_stands_still(
        self, lti_platform, launch
    ):
        grade = due_grade(launch, score_timestamp=timezone.now() + timedelta(hours=1))
        graded(launch, 100)
        before = grade.score_timestamp
        claimed = LtiRepository.claim_grade(grade.id, timedelta(0))
        assert claimed.score_timestamp > before

    def test_an_account_deleted_during_a_send(self, lti_platform, launch):
        graded(launch, 100)
        grade = due_grade(launch)
        lti_platform.on_score = lambda _: LtiGrade.objects.all().delete()
        lti_grade_service.send_grade(grade.id)
        assert not LtiGrade.objects.exists()


# ─── One sender per platform ───────────────────────────────────────────────


HUNG = PlatformUnavailable("ReadTimeout")


class TestLoad:
    """The worker that sends grades also grades submissions, so a platform
    that hangs may never take more than one of its slots."""

    @pytest.fixture
    def grades(self, launch) -> list[LtiGrade]:
        """Three people's grades, due."""
        launches = [launch] + [
            LtiLaunchFactory(resource_link=launch.resource_link) for _ in range(2)
        ]
        for one in launches:
            graded(one, 70)
        return [due_grade(one) for one in launches]

    def states(self) -> list[str]:
        return sorted(LtiGrade.objects.values_list("status", flat=True))

    def send(self, platform, **options) -> None:
        lti_grade_service.send_grades(platform.registration.id, **options)

    def pause_ends(self, platform) -> None:
        cache.delete(f"lti:paused:{platform.registration.id}")

    def test_one_sender_sends_them_all(self, lti_platform, grades):
        self.send(lti_platform)
        assert given(lti_platform) == [70, 70, 70]
        assert {score.body["userId"] for score in lti_platform.scores} == {
            grade.account.sub for grade in grades
        }
        assert self.states() == ["sent"] * 3

    def test_the_beat_asks_for_one_sender_per_platform(
        self, lti_platform, grades, commit
    ):
        other = LtiGradeFactory().account.registration_id
        with patch.object(send_lti_grades, "delay") as delay, commit():
            send_due_lti_grades()
        asked = [call.args[0] for call in delay.call_args_list]
        assert sorted(asked) == sorted([lti_platform.registration.id, other])

    def test_never_two_at_once(self, lti_platform, grades):
        requests = []

        def meanwhile(_):
            before = len(lti_platform.requests)
            self.send(lti_platform)
            requests.append(len(lti_platform.requests) - before)

        lti_platform.on_score = meanwhile
        self.send(lti_platform)
        assert requests == [0, 0, 0]
        assert self.states() == ["sent"] * 3

    @pytest.mark.parametrize(
        ("score_answers", "token_answers", "requests"),
        [
            ([HUNG], [], 2),
            ([], [HUNG], 1),
            ([answer(429)], [], 2),
            ([], [answer(400, {"error": "invalid_client"})], 1),
            # A second time with a new token.
            ([answer(401)] * 2, [], 4),
        ],
        ids=["score hangs", "token hangs", "throttled", "no token", "key off"],
    )
    def test_a_platform_in_trouble_is_asked_once_and_left_alone(
        self, lti_platform, grades, commit, score_answers, token_answers, requests
    ):
        lti_platform.score_answers = list(score_answers)
        lti_platform.token_answers = list(token_answers)
        lti_platform.requests.clear()
        self.send(lti_platform)
        assert len(lti_platform.requests) == requests
        # The others lose no try over it.
        assert self.states() == ["pending", "pending", "retry"]
        assert sorted(LtiGrade.objects.values_list("attempts", flat=True)) == [0, 0, 1]
        # Whoever asks: the beat, or a student who submits.
        with commit():
            send_due_lti_grades()
            ProgressService.process_submission(
                graded(LtiLaunch.objects.latest("id"), 90)
            )
        assert len(lti_platform.requests) == requests

        # A minute later.
        self.pause_ends(lti_platform)
        LtiGrade.objects.update(next_attempt_at=timezone.now())
        with commit():
            send_due_lti_grades()
        assert self.states() == ["sent"] * 3

    @pytest.mark.parametrize("status", [404, 422, 500, 503])
    def test_what_is_wrong_with_one_grade_does_not_stop_the_others(
        self, lti_platform, grades, status
    ):
        lti_platform.score_answers = [answer(status)]
        self.send(lti_platform)
        assert len(lti_platform.scores) == 3
        assert self.states().count("sent") == 2

    def test_another_platform_is_not_held_up(self, lti_platform, grades, commit):
        other = LtiGradeFactory()
        lti_platform.token_answers = [HUNG]
        with commit():
            send_due_lti_grades()
        other.refresh_from_db()
        # Tried: it has no work.
        assert other.status == LtiGradeStatus.FAILED

    def test_resend_does_not_wait_for_the_pause(self, lti_platform, grades, commit):
        lti_platform.score_answers = [HUNG]
        self.send(lti_platform)
        with commit():
            lti_grade_service.resend([grades[2].id])
        grades[2].refresh_from_db()
        assert grades[2].status == LtiGradeStatus.SENT

    def test_one_marked_during_the_last_send_is_not_forgotten(
        self, lti_platform, launch, commit
    ):
        graded(launch, 70)
        due_grade(launch)
        late = LtiLaunchFactory(resource_link=launch.resource_link)

        def meanwhile(_):
            lti_platform.on_score = lambda _: None
            graded(late, 30)
            due_grade(late)
            # Its own task finds a sender at work.
            self.send(lti_platform)

        lti_platform.on_score = meanwhile
        with commit():
            self.send(lti_platform)
        assert given(lti_platform) == [70, 30]

    def test_a_long_queue_is_sent_in_several_goes(
        self, lti_platform, grades, commit, monkeypatch
    ):
        monkeypatch.setattr(lti_grade_service, "SEND_FOR_SECONDS", 0)
        with (
            patch.object(
                send_lti_grades, "delay", side_effect=send_lti_grades.delay
            ) as delay,
            commit(),
        ):
            self.send(lti_platform)
            assert len(lti_platform.scores) == 1
        assert self.states() == ["sent"] * 3
        assert delay.call_count == 2

    def test_a_sender_that_breaks_off_gives_its_turn_back(self, lti_platform, grades):
        class TimeLimit(BaseException):
            """As gevent's: not an ``Exception``."""

        def stopped(_):
            raise TimeLimit

        lti_platform.on_score = stopped
        with pytest.raises(TimeLimit):
            self.send(lti_platform)
        lti_platform.on_score = lambda _: None
        self.send(lti_platform)
        assert len(lti_platform.scores) == 1, "not within a minute"
        self.pause_ends(lti_platform)
        self.send(lti_platform)
        assert self.states() == ["pending", "sent", "sent"]

    def test_a_turn_outlasts_its_sender(self):
        limit = lti_grade_service.SENDER_TIME_LIMIT
        assert send_lti_grades.time_limit == limit
        longest = 4 * (lti_http.TOTAL_TIMEOUT_SECONDS + lti_http.READ_TIMEOUT_SECONDS)
        assert lti_grade_service.CLAIM_FOR.total_seconds() > longest
        assert lti_grade_service.SEND_FOR_SECONDS + longest < limit
        assert limit < lti_grade_service._TURN_SECONDS


# ─── What the visitor is told ──────────────────────────────────────────────


class TestStatus:
    @pytest.mark.parametrize(
        ("status", "posted", "state"),
        [
            ("pending", None, "sending"),
            ("pending", 40, "sending"),
            ("retry", 40, "retrying"),
            ("failed", None, "failed"),
            ("sent", 100, "sent"),
        ],
    )
    def test_a_grade(self, lti_platform, embed, status, posted, state):
        _, token = lti_platform.visitor(embed)
        due_grade(
            LtiLaunch.objects.get(),
            status=status,
            posted_score=posted,
            last_error="422 About the person",
        )
        shown = embed_client(token).get(GRADE_URL)
        assert shown.status_code == 200
        assert shown.data == {"state": state, "score": posted}

    def test_only_ones_own(self, lti_platform, embed):
        lti_platform.visitor(embed)
        due_grade(LtiLaunch.objects.get(), status="sent", posted_score=100)
        _, token = lti_platform.visitor(embed, sub="sub-bob")
        assert embed_client(token).get(GRADE_URL).data["state"] == "none"

    def test_other_visitors_are_refused(self, lti_platform):
        _, token = visitor(EmbedFactory())
        assert embed_client(token).get(GRADE_URL).status_code == 403
        user = APIClient()
        user.force_authenticate(UserProfileFactory().user)
        assert user.get(GRADE_URL).status_code == 403
        assert APIClient().get(GRADE_URL).status_code in (401, 403)

    def test_nothing_can_be_written_to_it(self, lti_platform, embed):
        _, token = lti_platform.visitor(embed)
        assert embed_client(token).post(GRADE_URL, {}).status_code == 405


# ─── What is kept, and what is not ─────────────────────────────────────────


def test_nothing_secret_or_personal_is_logged(lti_platform, launch, logs):
    graded(launch, 100)
    grade = due_grade(launch)
    lti_platform.score_answers = [
        answer(422, refused("Ada Lovelace is not a student")),
        answer(204),
    ]
    assertions = []
    transport = lti_platform.transport

    def watch(method, url, *, headers, data):
        if isinstance(data, dict):
            assertions.append(data["client_assertion"])
        return transport(method, url, headers=headers, data=data)

    with patch("purplex.embed.services.lti_http.transport", watch):
        lti_grade_service.send_grade(grade.id)
        lti_grade_service.resend([grade.id])
        lti_grade_service.send_grade(grade.id)

    assert "LTI grade not sent" in logs.text
    assert "LTI grade sent" in logs.text
    secrets = {
        "access token": lti_platform.access_tokens[0],
        "client assertion": assertions[0],
        "sub": "sub-ada",
        "what the platform said": "Lovelace",
    }
    assert not {name for name, value in secrets.items() if value in logs.text}


def test_grades_are_in_the_persons_data_export_and_go_with_the_account(
    lti_platform, launch
):
    graded(launch, 100)
    lti_grade_service.send_grade(due_grade(launch).id)
    LtiGradeFactory(account=launch.account)
    user = launch.account.user
    [sent] = DataExportService.export_user_data(user)["profile"]["lti_account"][
        "grades_sent"
    ]
    assert (sent["gradebook_column"], sent["score"]) == (COLUMN_URL, 100)
    assert sent["sent_at"]
    DataDeletionService.request_deletion(user)
    DataDeletionService.execute_hard_deletion(user)
    assert not LtiGrade.objects.exists()


# ─── Staff ─────────────────────────────────────────────────────────────────


class TestAdmin:
    LIST = "/django-admin/embed/ltigrade/"

    @pytest.fixture
    def failed(self, launch) -> LtiGrade:
        graded(launch, 100)
        return due_grade(
            launch, status="failed", next_attempt_at=None, last_error="404 Not found"
        )

    def test_the_list_says_what_went_wrong_and_resends(
        self, client, lti_platform, failed, commit
    ):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        page = client.get(self.LIST).content.decode()
        assert "404 Not found" in page
        assert "/api/lti/courses/1/line_items/2" in page
        assert client.get(f"{self.LIST}{failed.pk}/change/").status_code == 200
        for expected in ([100], [100, 100]):
            with commit():
                response = client.post(
                    self.LIST, {"action": "resend", "_selected_action": [failed.pk]}
                )
            assert response.status_code == 302
            assert given(lti_platform) == expected
            failed.refresh_from_db()
            assert (failed.status, failed.last_error) == (LtiGradeStatus.SENT, "")

    def test_looking_is_not_resending(self, client, lti_platform, failed):
        from django.contrib.auth.models import Permission

        staff = UserFactory(is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename="view_ltigrade"))
        client.force_login(staff)
        assert "Resend" not in client.get(self.LIST).content.decode()
        client.post(self.LIST, {"action": "resend", "_selected_action": [failed.pk]})
        failed.refresh_from_db()
        assert failed.status == LtiGradeStatus.FAILED


class TestCheckCommand:
    def _run(self, reference) -> str:
        out = StringIO()
        try:
            call_command("lti_check", str(reference), stdout=out)
        except CommandError as error:
            return f"{out.getvalue()}\nCommandError: {error}"
        return out.getvalue()

    def test_all_well(self, lti_platform):
        for reference in (
            lti_platform.registration.client_id,
            lti_platform.registration.pk,
        ):
            out = self._run(reference)
            assert out.count("  ok  ") == 5, out
            assert "FAILED" not in out
        assert lti_platform.access_tokens[0] not in out
        assert lti_platform.scores == []

    def test_everything_wrong_is_listed(self, lti_platform, settings):
        settings.LTI_EMBED_ENABLED = False
        settings.LTI_TOOL_PRIVATE_KEY = ""
        lti_platform.deployment.active = False
        lti_platform.deployment.save()
        lti_platform.key_set_answer = answer(404)
        out = self._run(lti_platform.registration.client_id)
        for problem in (
            "LTI embeds: LTI_EMBED_ENABLED is off",
            "Registration: no active deployment",
            "Purplex's key: LTI_TOOL_PRIVATE_KEY is not set",
            "Platform's key set: status 404",
            "Access token: LTI_TOOL_PRIVATE_KEY is not set",
            "5 of 5 checks failed",
        ):
            assert problem in out

    def test_a_token_the_platform_does_not_give(self, lti_platform):
        lti_platform.token_answers = [
            answer(400, {"error": "invalid_scope"}),
            answer(200, {"access_token": "t", "expires_in": 5, "scope": "openid"}),
        ]
        out = self._run(lti_platform.registration.client_id)
        assert "FAILED  Access token: No access token: 400 invalid_scope" in out
        out = self._run(lti_platform.registration.client_id)
        assert "FAILED  Access token: granted, but not for posting scores" in out

    def test_inactive_is_said(self, lti_platform):
        lti_platform.registration.active = False
        lti_platform.registration.save()
        out = self._run(lti_platform.registration.client_id)
        assert "FAILED  Registration: not active" in out
        assert "1 of 5 checks failed" in out

    @pytest.mark.parametrize("reference", ["nobody", "9" * 30])
    def test_unknown(self, lti_platform, reference):
        assert "No LTI registration" in self._run(reference)
