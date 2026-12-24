"""The question a probeable problem's box starts with (issue #170).

The author's ``default_probe``, else the inputs of the first sample test case
that is not hidden. Students get its inputs only, and asking it is free.
"""

import json
from unittest.mock import patch

import pytest
from django.core.cache import cache

from purplex.problems_app.services.probe_service import ProbeService
from purplex.submissions.models import ActivityEvent
from purplex.users_app.models import ConsentType
from tests.factories import (
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    TestCaseFactory,
    UserConsentFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

ORACLE_CALL = "purplex.problems_app.services.oracle_service.OracleService.call"
SIGNATURE = "def f(xs: list[int], label: str) -> int"
QUESTION = {"xs": [1, 2], "label": "a"}
SECRET = 987654321
# Too long to turn up in an id or a timestamp, and still a 32-bit int.
HIDDEN_INPUT = 1987654321

FACTORIES = {
    "probeable_code": ProbeableCodeProblemFactory,
    "probeable_spec": ProbeableSpecProblemFactory,
}
SOLUTIONS = {
    "python": "def f(xs, label):\n    return 1",
    "java": "public static int f(int[] xs, String label) { return 1; }",
    "c": "int f(int* xs, int xs_length, const char* label) { return 1; }",
}

both_types = pytest.mark.parametrize("problem_type", list(FACTORIES))
languages = pytest.mark.parametrize("language", list(SOLUTIONS))


@pytest.fixture(autouse=True)
def environment(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]
    cache.clear()


@pytest.fixture(autouse=True)
def oracle():
    with patch(ORACLE_CALL, return_value={"ok": True, "result": 4}) as call:
        yield call


def make(problem_type="probeable_code", **fields):
    return FACTORIES[problem_type](
        **{
            "is_active": True,
            "function_name": "f",
            "function_signature": SIGNATURE,
            **fields,
        }
    )


def sample(problem, inputs, **fields):
    return TestCaseFactory(
        problem=problem,
        inputs=inputs,
        **{"expected_output": SECRET, "is_sample": True, "is_hidden": False, **fields},
    )


class TestAuthoring:
    def create(self, client, problem_type="probeable_code", language="python", **extra):
        return client.post(
            "/api/admin/problems/",
            {
                "problem_type": problem_type,
                "title": f"Client {problem_type} {language}",
                "description": "Label the numbers.",
                "programming_language": language,
                "function_signature": SIGNATURE,
                "function_name": "f",
                "reference_solution": SOLUTIONS[language],
                "test_cases": [{"inputs": [[1], "a"], "expected_output": 1}],
                **extra,
            },
            format="json",
        )

    @both_types
    @languages
    def test_a_valid_question_round_trips(self, admin_client, problem_type, language):
        created = self.create(
            admin_client, problem_type, language, default_probe=QUESTION
        )
        assert created.status_code == 201, created.data
        read = admin_client.get(f"/api/admin/problems/{created.data['slug']}/")
        assert read.data["default_probe"] == QUESTION

    @both_types
    def test_it_is_optional_and_can_be_cleared(self, admin_client, problem_type):
        assert self.create(admin_client, problem_type).data["default_probe"] is None
        problem = make(problem_type, default_probe=QUESTION)
        response = admin_client.put(
            f"/api/admin/problems/{problem.slug}/",
            {"problem_type": problem_type, "default_probe": None},
            format="json",
        )
        assert response.status_code == 200, response.data
        problem.refresh_from_db()
        assert problem.default_probe is None

    @both_types
    @languages
    @pytest.mark.parametrize(
        "question, message",
        [
            ({"xs": [1]}, "Missing required parameters: label"),
            ({**QUESTION, "z": 1}, "Unknown parameters: z"),
            ({"xs": ["a"], "label": "a"}, "Parameter 'xs' must be"),
            ({"xs": [1], "label": 5}, "Parameter 'label' must be"),
            ([[1], "a"], "Must be an object"),
        ],
    )
    def test_a_question_that_does_not_fit_is_a_clear_400(
        self, admin_client, problem_type, language, question, message
    ):
        response = self.create(
            admin_client, problem_type, language, default_probe=question
        )
        assert response.status_code == 400
        assert message in str(response.data)
        assert "default_probe" in str(response.data)

    @pytest.mark.parametrize(
        "language, question",
        [
            ("java", {"xs": [2**31], "label": "a"}),
            ("c", {"xs": [2**31], "label": "a"}),
            ("c", {"xs": [1], "label": "a\u0000"}),
        ],
    )
    def test_the_rules_of_the_language_apply(self, admin_client, language, question):
        response = self.create(admin_client, language=language, default_probe=question)
        assert response.status_code == 400
        assert "is not valid" in str(response.data)

    def test_a_save_without_the_field_keeps_it(self, admin_client):
        """The editor leaves it out when it cannot show the saved value."""
        problem = make(default_probe=QUESTION)
        response = admin_client.put(
            f"/api/admin/problems/{problem.slug}/",
            {"problem_type": "probeable_code", "title": "Renamed"},
            format="json",
        )
        assert response.status_code == 200, response.data
        problem.refresh_from_db()
        assert (problem.title, problem.default_probe) == ("Renamed", QUESTION)

    def test_a_new_signature_must_still_fit_it(self, admin_client):
        problem = make(default_probe=QUESTION)
        response = admin_client.put(
            f"/api/admin/problems/{problem.slug}/",
            {
                "problem_type": "probeable_code",
                "function_signature": "def f(xs: list[int]) -> int",
            },
            format="json",
        )
        assert response.status_code == 400
        assert "Unknown parameters: label" in str(response.data)


class TestWhichQuestion:
    @both_types
    def test_the_authors_question_comes_first(self, problem_type):
        problem = make(problem_type, default_probe=QUESTION)
        sample(problem, [[9], "z"])
        assert ProbeService.default_question(problem) == QUESTION

    def test_parameters_are_in_signature_order(self):
        problem = make(default_probe=QUESTION)
        problem.refresh_from_db()
        assert list(ProbeService.default_question(problem)) == ["xs", "label"]

    @both_types
    def test_else_the_first_sample_in_order(self, problem_type):
        problem = make(problem_type)
        sample(problem, [[2], "second"], order=2)
        sample(problem, [[0], "not a sample"], order=0, is_sample=False)
        sample(problem, [[1], "first"], order=1)
        assert ProbeService.default_question(problem) == {"xs": [1], "label": "first"}

    @both_types
    def test_never_a_hidden_test_even_if_marked_as_a_sample(self, problem_type):
        problem = make(problem_type)
        sample(problem, [[1], "hidden"], order=0, is_hidden=True)
        assert ProbeService.default_question(problem) is None
        sample(problem, [[2], "shown"], order=1)
        assert ProbeService.default_question(problem) == {"xs": [2], "label": "shown"}

    @pytest.mark.parametrize("inputs", [[[1]], [[1], "a", 3], ["x", "a"]])
    def test_a_sample_that_does_not_fit_leaves_the_box_empty(self, inputs):
        problem = make()
        sample(problem, inputs)
        assert ProbeService.default_question(problem) is None

    @pytest.mark.parametrize("inputs", [5, "ab", {"xs": [1], "label": "a"}])
    def test_inputs_that_are_not_a_list_leave_the_box_empty(self, inputs):
        problem = make()
        # Never stored by the API, but nothing in the database refuses it
        sample(problem, inputs)
        assert ProbeService.default_question(problem) is None

    def test_none_without_either(self):
        assert ProbeService.default_question(make()) is None


class TestStudentPayload:
    @both_types
    @languages
    @pytest.mark.parametrize("authored", [True, False])
    def test_has_the_inputs_and_no_answer(
        self, authenticated_client, oracle, problem_type, language, authored
    ):
        problem = make(
            problem_type,
            programming_language=language,
            reference_solution=SOLUTIONS[language],
            default_probe=QUESTION if authored else None,
        )
        sample(problem, [[7], "s"])
        sample(problem, [[HIDDEN_INPUT], "h"], order=1, is_hidden=True)
        problem_set = ProblemSetMembershipFactory(
            problem=problem, problem_set__is_public=True
        ).problem_set

        response = authenticated_client.get(f"/api/problem-sets/{problem_set.slug}/")
        assert response.status_code == 200
        [payload] = response.data["problems"]
        config = payload["probe_config"]
        assert config["default_input"] == (
            QUESTION if authored else {"xs": [7], "label": "s"}
        )
        assert str(SECRET) not in json.dumps(config)
        assert str(HIDDEN_INPUT) not in json.dumps(response.data, default=str)
        oracle.assert_not_called()

    @both_types
    def test_a_malformed_sample_does_not_break_the_page(
        self, authenticated_client, problem_type
    ):
        problem = make(problem_type)
        sample(problem, 5)
        problem_set = ProblemSetMembershipFactory(
            problem=problem, problem_set__is_public=True
        ).problem_set
        response = authenticated_client.get(f"/api/problem-sets/{problem_set.slug}/")
        assert response.status_code == 200
        [payload] = response.data["problems"]
        assert payload["probe_config"]["default_input"] is None

    def test_the_fallback_adds_no_query_per_problem(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from purplex.problems_app.services.student_service import StudentService

        problem_set = ProblemSetFactory()

        def add():
            problem = make()
            sample(problem, [[7], "s"])
            ProblemSetMembershipFactory(problem=problem, problem_set=problem_set)

        def queries():
            with CaptureQueriesContext(connection) as captured:
                StudentService.get_problem_set_problems(problem_set)
            return len(captured)

        add()
        one = queries()
        add()
        add()
        assert queries() == one


class TestAsking:
    def ask(self, client, problem, question):
        response = client.post(
            f"/api/problems/{problem.slug}/probe/", {"input": question}, format="json"
        )
        assert response.status_code == 200, response.data
        return response.data

    @both_types
    @pytest.mark.parametrize("mode", ["timed", "cooldown"])
    @pytest.mark.parametrize("authored", [True, False])
    def test_the_default_question_is_free(
        self, authenticated_client, user, problem_type, mode, authored
    ):
        problem = make(
            problem_type,
            probe_mode=mode,
            max_probes=1,
            default_probe=QUESTION if authored else None,
        )
        sample(problem, [[1, 2], "a"])

        first = self.ask(authenticated_client, problem, QUESTION)
        assert (first["success"], first["result"]) == (True, 4)
        assert first["is_default"] is True
        assert first["probe_status"]["remaining"] == 1
        assert first["probe_status"]["used"] == 0
        assert len(ProbeService.get_probe_history(problem.id, user.id)) == 1

        second = self.ask(authenticated_client, problem, {"xs": [3], "label": "b"})
        assert second["is_default"] is False
        assert second["probe_status"]["remaining"] == 0
        # Other questions are refused now; the free one still is not
        third = self.ask(authenticated_client, problem, {"xs": [4], "label": "b"})
        assert third["success"] is False
        assert self.ask(authenticated_client, problem, QUESTION)["success"] is True

    def test_a_malformed_sample_does_not_stop_a_question(self, authenticated_client):
        problem = make(probe_mode="timed", max_probes=2)
        sample(problem, 5)
        answer = self.ask(authenticated_client, problem, QUESTION)
        assert (answer["success"], answer["is_default"]) == (True, False)
        assert answer["probe_status"]["remaining"] == 1

    def test_a_failed_default_question_gives_nothing_back(
        self, authenticated_client, oracle
    ):
        problem = make(probe_mode="timed", max_probes=2, default_probe=QUESTION)
        self.ask(authenticated_client, problem, {"xs": [3], "label": "b"})
        oracle.return_value = {"ok": False, "error_type": "Timeout"}
        answer = self.ask(authenticated_client, problem, QUESTION)
        assert answer["success"] is False
        assert answer["probe_status"]["remaining"] == 1
        assert answer["probe_status"]["used"] == 1

    def test_it_is_marked_and_left_out_of_the_research_count(
        self, authenticated_client, user
    ):
        UserConsentFactory(
            user=user, consent_type=ConsentType.BEHAVIORAL_TRACKING, granted=True
        )
        problem = make(default_probe=QUESTION, probe_first_reminder=True)
        answer = self.ask(authenticated_client, problem, QUESTION)
        event = ActivityEvent.objects.get(problem=problem, event_type="probe.execute")
        assert event.payload["is_default"] is True

        def count():
            context = ProbeService.submission_context(problem, user)
            return context["probes_since_last_submission"]

        assert count() == 0
        # The student did ask the client, so the reminder does not say otherwise
        assert answer["probe_status"]["reminder_due"] is False

        self.ask(authenticated_client, problem, {"xs": [3], "label": "b"})
        assert count() == 1

    def test_older_events_without_the_mark_still_count(self, user):
        from purplex.submissions.activity_event_service import ActivityEventService

        problem = make()
        ActivityEventService.record_best_effort(
            user=user,
            event_type="probe.execute",
            payload={"success": True},
            problem=problem,
        )
        count = ProbeService.probes_since_last_submission(
            problem, user.id, count_default=False
        )
        assert count == 1
