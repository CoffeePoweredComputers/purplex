"""Probe modes, the reminder and what is recorded, through the API.

The oracle and the Celery queue are patched; Redis and the database are real.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from purplex.problems_app.services.probe_service import ProbeService
from purplex.submissions.models import ActivityEvent, Submission
from purplex.users_app.models import ConsentType
from purplex.users_app.services.data_export_service import DataExportService
from tests.factories import (
    McqProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetMembershipFactory,
    SubmissionFactory,
    UserConsentFactory,
    UserFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

ORACLE_CALL = "purplex.problems_app.services.oracle_service.OracleService.call"

MODES = ["explore", "timed", "cooldown"]
FACTORIES = {
    "probeable_code": ProbeableCodeProblemFactory,
    "probeable_spec": ProbeableSpecProblemFactory,
}
ANSWERS = {
    ("probeable_code", "python"): "def mystery(x):\n    return x * 2",
    ("probeable_code", "java"): "public static int mystery(int x) { return x; }",
    ("probeable_code", "c"): "int mystery(int x) { return x; }",
}
SPEC_ANSWER = "It should return the number multiplied by itself."

both_types = pytest.mark.parametrize("problem_type", list(FACTORIES))


@pytest.fixture(autouse=True)
def environment(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]
    settings.PRIVACY_ENABLE_AI_CONSENT_GATE = False
    cache.clear()


@pytest.fixture(autouse=True)
def oracle():
    with patch(ORACLE_CALL, return_value={"ok": True, "result": 4}) as call:
        yield call


@pytest.fixture(autouse=True)
def queue():
    """Both handlers' Celery queue."""
    with (
        patch(
            "purplex.problems_app.handlers.probeable_code.handler.enqueue",
            return_value=SimpleNamespace(id="task"),
        ) as code,
        patch(
            "purplex.problems_app.handlers.probeable_spec.handler.enqueue",
            return_value=SimpleNamespace(id="task"),
        ) as spec,
    ):
        yield SimpleNamespace(probeable_code=code, probeable_spec=spec)


@pytest.fixture
def consent(user):
    return UserConsentFactory(
        user=user, consent_type=ConsentType.BEHAVIORAL_TRACKING, granted=True
    )


def make(problem_type="probeable_code", language="python", **settings):
    traits = {} if language == "python" else {language: True}
    return FACTORIES[problem_type](
        **{
            "is_active": True,
            "max_probes": 2,
            "cooldown_attempts": 1,
            "cooldown_refill": 1,
            **traits,
            **settings,
        }
    )


def probe(client, problem, x=1):
    response = client.post(
        f"/api/problems/{problem.slug}/probe/", {"input": {"x": x}}, format="json"
    )
    assert response.status_code == 200, response.data
    return response.data


def get_status(client, problem):
    response = client.get(f"/api/problems/{problem.slug}/probe/status/")
    assert response.status_code == 200
    return response.data


def submit(client, problem, **extra):
    membership = ProblemSetMembershipFactory(problem=problem)
    answer = ANSWERS.get(
        (problem.problem_type, problem.programming_language), SPEC_ANSWER
    )
    return client.post(
        "/api/submit/",
        {
            "problem_slug": problem.slug,
            "problem_set_slug": membership.problem_set.slug,
            "raw_input": answer,
            **extra,
        },
        format="json",
    )


def context_of(problem):
    return (
        Submission.objects.filter(problem=problem).latest("submitted_at").probe_context
    )


class TestModes:
    @both_types
    def test_explore_never_refuses(self, authenticated_client, problem_type):
        problem = make(problem_type, probe_mode="explore")
        for x in range(6):
            assert probe(authenticated_client, problem, x)["success"] is True
        now = get_status(authenticated_client, problem)
        assert (now["mode"], now["remaining"], now["used"]) == ("explore", None, 6)

    @both_types
    def test_timed_refuses_when_empty_and_refills(
        self, authenticated_client, problem_type, oracle
    ):
        problem = make(problem_type, probe_mode="timed", refill_seconds=30)
        with patch.object(ProbeService, "_now_ms", return_value=1_000_000) as clock:
            probe(authenticated_client, problem, 1)
            second = probe(authenticated_client, problem, 2)
            assert second["probe_status"]["remaining"] == 0
            assert second["probe_status"]["seconds_to_next_probe"] == 30
            refused = probe(authenticated_client, problem, 3)
            assert refused["success"] is False
            assert refused["probe_status"]["can_probe"] is False
            assert oracle.call_count == 2

            clock.return_value += 30_000
            assert get_status(authenticated_client, problem)["can_probe"] is True
            assert probe(authenticated_client, problem, 3)["success"] is True

    @both_types
    def test_cooldown_refills_after_a_graded_submission(
        self, authenticated_client, user, problem_type
    ):
        problem = make(problem_type, probe_mode="cooldown")
        probe(authenticated_client, problem, 1)
        probe(authenticated_client, problem, 2)
        assert probe(authenticated_client, problem, 3)["success"] is False
        ProbeService.record_submission(problem.id, user.id)
        assert probe(authenticated_client, problem, 3)["success"] is True

    @pytest.mark.parametrize("mode", ["timed", "cooldown"])
    def test_an_error_answer_is_not_charged(self, authenticated_client, oracle, mode):
        problem = make(probe_mode=mode)
        oracle.return_value = {
            "ok": False,
            "error_type": "ZeroDivisionError",
            "error": "division by zero",
        }
        body = probe(authenticated_client, problem)
        assert body["error"] == "division by zero"
        assert body["probe_status"]["remaining"] == 2
        assert body["probe_status"]["used"] == 0

    @pytest.mark.parametrize("mode", MODES)
    def test_students_get_the_settings_of_the_mode(self, authenticated_client, mode):
        problem = make(probe_mode=mode)
        now = get_status(authenticated_client, problem)
        for key in ("mode", "remaining", "used", "can_probe", "message"):
            assert key in now
        expected = {
            "explore": set(),
            "timed": {"max_probes", "refill_seconds", "seconds_to_next_probe"},
            "cooldown": {"max_probes", "cooldown_attempts", "cooldown_refill"},
        }[mode]
        assert expected <= set(now)

    @both_types
    def test_a_leftover_block_row_is_unlimited(
        self, authenticated_client, problem_type
    ):
        """A worker of the previous release can still write one during a deploy."""
        problem = make(problem_type, probe_mode="block")
        for x in range(4):
            assert probe(authenticated_client, problem, x)["success"] is True
        assert get_status(authenticated_client, problem)["mode"] == "explore"


class TestSubmitIsNeverRefused:
    """No probe mode, state, reminder or client report stops a submission."""

    @pytest.mark.parametrize("reminder", [False, True], ids=["plain", "reminder"])
    @pytest.mark.parametrize("state", ["never_probed", "some_left", "exhausted"])
    @pytest.mark.parametrize("mode", [*MODES, "block"])
    @pytest.mark.parametrize("language", ["python", "java", "c"])
    @both_types
    def test_in_any_mode_and_state(
        self,
        authenticated_client,
        queue,
        problem_type,
        language,
        mode,
        state,
        reminder,
    ):
        problem = make(
            problem_type, language, probe_mode=mode, probe_first_reminder=reminder
        )
        for x in range({"never_probed": 0, "some_left": 1, "exhausted": 3}[state]):
            probe(authenticated_client, problem, x)
        # Twice: the second one has no probe since the first.
        for _ in range(2):
            response = submit(authenticated_client, problem)
            assert response.status_code == 202, response.data
        assert getattr(queue, problem_type).call_count == 2
        assert Submission.objects.filter(problem=problem, score=0).count() == 2

    @pytest.mark.parametrize(
        "report", ["accepted", "nonsense", "", 7, None, {"a": [1]}, ["accepted"]]
    )
    def test_whatever_the_client_reports(self, authenticated_client, consent, report):
        problem = make(probe_first_reminder=True)
        response = submit(authenticated_client, problem, probe_reminder=report)
        assert response.status_code == 202
        expected = "accepted" if report == "accepted" else None
        assert context_of(problem)["reminder"] == expected


class TestReminderDue:
    @both_types
    def test_follows_probes_and_submissions(
        self, authenticated_client, user, problem_type
    ):
        problem = make(problem_type, probe_mode="explore", probe_first_reminder=True)
        assert get_status(authenticated_client, problem)["reminder_due"] is True
        assert probe(authenticated_client, problem)["probe_status"]["reminder_due"] is (
            False
        )
        assert get_status(authenticated_client, problem)["reminder_due"] is False
        submit(authenticated_client, problem)
        assert get_status(authenticated_client, problem)["reminder_due"] is True
        history = authenticated_client.get(
            f"/api/problems/{problem.slug}/probe/history/"
        )
        assert history.data["probe_status"]["reminder_due"] is True

    def test_an_unanswered_probe_does_not_count(self, authenticated_client, oracle):
        problem = make(probe_first_reminder=True)
        oracle.return_value = {"ok": False, "error_type": "Busy", "error": "busy"}
        body = probe(authenticated_client, problem)
        assert body["probe_status"]["reminder_due"] is True

    def test_is_never_due_when_the_author_left_it_off(self, authenticated_client):
        assert get_status(authenticated_client, make())["reminder_due"] is False

    def test_other_students_do_not_count(self, authenticated_client):
        problem = make(probe_first_reminder=True)
        other = APIClient()  # the client fixtures all share one APIClient
        other.force_authenticate(user=UserFactory())
        probe(other, problem)
        assert get_status(authenticated_client, problem)["reminder_due"] is True


RULES = {
    "explore": {"probe_mode": "explore"},
    "timed": {"probe_mode": "timed", "max_probes": 2, "refill_seconds": 60},
    "cooldown": {
        "probe_mode": "cooldown",
        "max_probes": 2,
        "cooldown_attempts": 1,
        "cooldown_refill": 1,
    },
}


class TestRecord:
    @pytest.mark.parametrize("mode", MODES)
    def test_every_probe_stores_the_rules_in_force(self, authenticated_client, mode):
        """Without research consent: the event also drives the reminder."""
        problem = make(probe_mode=mode)
        probe(authenticated_client, problem)
        problem.probe_mode = "explore" if mode != "explore" else "timed"
        problem.max_probes = 99
        problem.save()
        event = ActivityEvent.objects.get(event_type="probe.execute")
        assert event.schema_version == 2
        assert event.payload["probe_mode"] == mode
        assert event.payload["rules"] == {**RULES[mode], "probe_first_reminder": False}

    @both_types
    @pytest.mark.parametrize("mode", MODES)
    def test_without_consent_only_the_rules_are_stored(
        self, authenticated_client, problem_type, mode
    ):
        problem = make(problem_type, probe_mode=mode, probe_first_reminder=True)
        probe(authenticated_client, problem)
        submit(authenticated_client, problem, probe_reminder="not_shown")
        assert context_of(problem) == {
            "schema_version": 1,
            **RULES[mode],
            "probe_first_reminder": True,
        }

    @both_types
    @pytest.mark.parametrize("mode", MODES)
    def test_with_consent_the_behaviour_is_stored_too(
        self, authenticated_client, consent, problem_type, mode
    ):
        problem = make(problem_type, probe_mode=mode, probe_first_reminder=True)
        probe(authenticated_client, problem, 1)
        probe(authenticated_client, problem, 2)
        submit(authenticated_client, problem, probe_reminder="not_shown")
        assert context_of(problem) == {
            "schema_version": 1,
            **RULES[mode],
            "probe_first_reminder": True,
            "probes_since_last_submission": 2,
            "reminder": "not_shown",
        }
        submit(authenticated_client, problem, probe_reminder="accepted")
        latest = context_of(problem)
        assert latest["probes_since_last_submission"] == 0
        assert latest["reminder"] == "accepted"

    def test_a_reminder_skipped_for_want_of_questions(
        self, authenticated_client, consent
    ):
        """The page skips it when ``can_probe`` is false, and says "not_shown"."""
        problem = make(probe_mode="timed", max_probes=1, probe_first_reminder=True)
        probe(authenticated_client, problem)
        submit(authenticated_client, problem, probe_reminder="not_shown")
        body = get_status(authenticated_client, problem)
        assert (body["can_probe"], body["reminder_due"]) == (False, True)
        submit(authenticated_client, problem, probe_reminder="not_shown")
        latest = context_of(problem)
        assert latest["probes_since_last_submission"] == 0
        assert latest["reminder"] == "not_shown"

    def test_no_reminder_outcome_when_the_author_left_it_off(
        self, authenticated_client, consent
    ):
        problem = make()
        submit(authenticated_client, problem, probe_reminder="accepted")
        assert "reminder" not in context_of(problem)

    def test_withdrawn_consent_stops_the_behaviour(
        self, authenticated_client, user, consent
    ):
        UserConsentFactory(
            user=user, consent_type=ConsentType.BEHAVIORAL_TRACKING, granted=False
        )
        problem = make()
        submit(authenticated_client, problem)
        assert "probes_since_last_submission" not in context_of(problem)

    def test_later_edits_do_not_rewrite_a_submission(self, authenticated_client):
        problem = make(probe_mode="timed", refill_seconds=45)
        submit(authenticated_client, problem)
        problem.probe_mode, problem.refill_seconds = "explore", 90
        problem.save()
        stored = context_of(problem)
        assert (stored["probe_mode"], stored["refill_seconds"]) == ("timed", 45)

    def test_other_problem_types_store_nothing(self, user):
        from purplex.submissions.services import SubmissionService

        problem = McqProblemFactory()
        submission = SubmissionService.create_submission(
            user=user,
            problem=problem,
            raw_input="a",
            submission_type="mcq",
            problem_set=ProblemSetMembershipFactory(problem=problem).problem_set,
        )
        submission.refresh_from_db()
        assert submission.probe_context == {}

    def test_students_can_export_what_is_stored(self, user):
        SubmissionFactory(user=user, probe_context={"probe_mode": "timed"})
        [row] = DataExportService._export_submissions(user)
        assert row["probe_context"] == {"probe_mode": "timed"}


class TestAuthoring:
    def payload(self, problem_type, **settings):
        return {
            "problem_type": problem_type,
            "title": f"Client {problem_type}",
            "description": "Find the smallest even value.",
            "function_signature": "def f(x: int) -> int",
            "function_name": "f",
            "reference_solution": "def f(x):\n    return x",
            "test_cases": [{"inputs": [1], "expected_output": 1}],
            **settings,
        }

    def create(self, client, problem_type, **settings):
        return client.post(
            "/api/admin/problems/",
            self.payload(problem_type, **settings),
            format="json",
        )

    @both_types
    def test_new_problems_are_unlimited_without_a_reminder(
        self, admin_client, problem_type
    ):
        response = self.create(admin_client, problem_type)
        assert response.status_code == 201, response.data
        assert response.data["probe_mode"] == "explore"
        assert response.data["probe_first_reminder"] is False

    @both_types
    def test_timed_settings_round_trip(self, admin_client, problem_type):
        settings = {
            "probe_mode": "timed",
            "max_probes": 4,
            "refill_seconds": 90,
            "probe_first_reminder": True,
        }
        created = self.create(admin_client, problem_type, **settings)
        assert created.status_code == 201, created.data
        read = admin_client.get(f"/api/admin/problems/{created.data['slug']}/")
        assert {key: read.data[key] for key in settings} == settings

    @both_types
    def test_block_is_saved_as_unlimited(self, admin_client, problem_type):
        response = self.create(admin_client, problem_type, probe_mode="block")
        assert response.status_code == 201, response.data
        assert response.data["probe_mode"] == "explore"

    @both_types
    def test_a_refill_out_of_bounds_is_a_clear_400(self, admin_client, problem_type):
        response = self.create(
            admin_client, problem_type, probe_mode="timed", refill_seconds=5
        )
        assert response.status_code == 400
        assert "Must be between 10 and 1800 seconds" in str(response.data)
