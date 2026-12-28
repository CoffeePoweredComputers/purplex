"""Writing the claim of a Refute problem: the predicate every save needs (#339),
and checking a claim against an input before the problem is saved.

``OracleService.call`` is patched in the check-claim tests, except the one that
runs a Python reference for real.
"""

from unittest.mock import patch

import pytest

from purplex.problems_app.models import RefuteProblem
from tests.factories import (
    ProblemSetMembershipFactory,
    RefuteProblemFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

ORACLE_CALL = "purplex.problems_app.services.oracle_service.OracleService.call"
COMPILE_CHECK = (
    "purplex.problems_app.services.oracle_service.OracleService.compile_error"
)

both_roles = pytest.mark.parametrize("role", ["admin", "instructor"])


@pytest.fixture(autouse=True)
def compiled_languages_enabled(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]


@pytest.fixture
def client(request, role):
    """A client with the role the test is parametrized with."""
    return request.getfixturevalue(f"{role}_client")


def new_problem(**overrides):
    data = {
        "problem_type": "refute",
        "title": "Always positive",
        "function_signature": "def f(x: int) -> int:",
        "reference_solution": "def f(x):\n    return x * 2",
        "claim_text": "f always returns a positive number",
        "claim_predicate": "result > 0",
        **overrides,
    }
    return {key: value for key, value in data.items() if value is not None}


# --- The predicate is required ------------------------------------------------


@both_roles
class TestPredicateRequired:
    @pytest.mark.parametrize("predicate", [None, "", "  \n"])
    def test_a_new_problem_needs_one(self, client, role, predicate):
        response = client.post(
            f"/api/{role}/problems/",
            new_problem(claim_predicate=predicate),
            format="json",
        )
        assert response.status_code == 400
        assert "claim predicate is required" in str(response.data["claim_predicate"])
        assert not RefuteProblem.objects.exists()

    @pytest.mark.parametrize("language", ["python", "java", "c"])
    @pytest.mark.parametrize(
        "sent",
        [
            {"title": "A better title"},
            {"title": "A better title", "claim_predicate": ""},
        ],
        ids=["left out", "blank"],
    )
    def test_an_edit_of_a_problem_without_one_is_refused(
        self, client, role, sent, language, instructor
    ):
        traits = {} if language == "python" else {language: True}
        problem = RefuteProblemFactory(
            created_by=instructor, claim_predicate="", **traits
        )
        title = problem.title
        response = client.put(
            f"/api/{role}/problems/{problem.slug}/", sent, format="json"
        )
        assert response.status_code == 400
        assert set(response.data) == {"claim_predicate"}
        problem.refresh_from_db()
        assert problem.title == title

    def test_an_edit_that_writes_one_is_saved(self, client, role, instructor):
        problem = RefuteProblemFactory(created_by=instructor, claim_predicate="")
        response = client.put(
            f"/api/{role}/problems/{problem.slug}/",
            {"claim_predicate": "result > x"},
            format="json",
        )
        assert response.status_code == 200, response.data
        problem.refresh_from_db()
        assert problem.claim_predicate == "result > x"

    def test_a_stored_one_need_not_be_sent(self, client, role, instructor):
        problem = RefuteProblemFactory(created_by=instructor)
        response = client.put(
            f"/api/{role}/problems/{problem.slug}/",
            {"title": "A better title"},
            format="json",
        )
        assert response.status_code == 200, response.data
        problem.refresh_from_db()
        assert problem.claim_predicate == "result > 0"

    def test_a_problem_without_one_still_loads(self, client, role, instructor):
        problem = RefuteProblemFactory(created_by=instructor, claim_predicate="")
        response = client.get(f"/api/{role}/problems/{problem.slug}/")
        assert response.status_code == 200
        assert response.data["claim_predicate"] == ""


@pytest.mark.parametrize(("value", "score"), [(-10, 100), (10, 0)])
def test_a_problem_without_a_predicate_still_grades(authenticated_client, value, score):
    problem = RefuteProblemFactory(claim_predicate="", is_active=True)
    membership = ProblemSetMembershipFactory(problem=problem)
    with patch(ORACLE_CALL, return_value={"ok": True, "result": value}):
        response = authenticated_client.post(
            "/api/submit/",
            {
                "problem_slug": problem.slug,
                "problem_set_slug": membership.problem_set.slug,
                "raw_input": '{"x": -5}',
            },
            format="json",
        )
    assert response.status_code == 200, response.data
    assert response.data["score"] == score


# --- The predicate of a Python problem can be evaluated -------------------------


class TestPythonPredicate:
    def test_a_new_one_is_checked(self, admin_client):
        for predicate, message in [
            ("result > 0 && x < 5", "must be a Python expression"),
            ("result > zero", "unknown name: zero"),
        ]:
            response = admin_client.post(
                "/api/admin/problems/",
                new_problem(claim_predicate=predicate),
                format="json",
            )
            assert response.status_code == 400
            assert message in str(response.data["claim_predicate"])

    def test_a_stored_one_never_stops_an_edit(self, admin_client):
        problem = RefuteProblemFactory(claim_predicate="result > zero")
        response = admin_client.put(
            f"/api/admin/problems/{problem.slug}/",
            {
                "title": "A better title",
                "claim_predicate": problem.claim_predicate,
                "function_signature": problem.function_signature,
            },
            format="json",
        )
        assert response.status_code == 200, response.data

    @pytest.mark.parametrize(
        "change",
        [
            {"claim_predicate": "result > nil"},
            {"function_signature": "def f(n: int) -> int"},
        ],
    )
    def test_a_stored_one_is_checked_once_it_is_about_something_new(
        self, admin_client, change
    ):
        problem = RefuteProblemFactory(claim_predicate="result > x")
        response = admin_client.put(
            f"/api/admin/problems/{problem.slug}/", change, format="json"
        )
        assert response.status_code == 400
        assert "unknown name" in str(response.data["claim_predicate"])


# --- POST /api/{admin,instructor}/check-claim/ ----------------------------------


def claim(**overrides):
    return {
        "programming_language": "python",
        "function_signature": "def f(x: int) -> int:",
        "reference_solution": "def f(x):\n    return abs(x)",
        "claim_predicate": "result > 0",
        "inputs": {"x": 0},
        **overrides,
    }


JAVA = {
    "programming_language": "java",
    "reference_solution": "public static int f(int x) { return Math.abs(x); }",
}


class TestCheckClaim:
    URL = "/api/admin/check-claim/"

    def check(self, client, outcome=None, **overrides):
        with patch(ORACLE_CALL, return_value=outcome) as call:
            response = client.post(self.URL, claim(**overrides), format="json")
        return response, call

    @both_roles
    def test_each_role_has_its_own(self, client, role):
        with patch(ORACLE_CALL, return_value={"ok": True, "result": 0}):
            response = client.post(f"/api/{role}/check-claim/", claim(), format="json")
        assert response.status_code == 200
        assert response.data == {
            "ok": True,
            "result": 0,
            "claim_holds": False,
            "predicate_error": None,
        }

    @both_roles
    def test_students_and_visitors_are_refused(self, api_client, user, role):
        url = f"/api/{role}/check-claim/"
        with patch(ORACLE_CALL) as call:
            assert api_client.post(url, claim(), format="json").status_code in (
                401,
                403,
            )
            api_client.force_authenticate(user=user)
            assert api_client.post(url, claim(), format="json").status_code == 403
        call.assert_not_called()

    def test_an_instructor_cannot_use_the_admin_one(self, instructor_client):
        response, call = self.check(instructor_client)
        assert response.status_code == 403
        call.assert_not_called()

    def test_the_claim_holds(self, admin_client):
        response, call = self.check(
            admin_client, {"ok": True, "result": 3}, inputs={"x": -3}
        )
        assert response.data["claim_holds"] is True
        assert response.data["result"] == 3
        call.assert_called_once_with(
            claim()["reference_solution"],
            "f",
            {"x": -3},
            language="python",
            signature="def f(x: int) -> int:",
        )

    def test_nothing_is_judged_without_a_predicate(self, admin_client):
        response, _ = self.check(
            admin_client, {"ok": True, "result": -1}, claim_predicate=" "
        )
        assert response.data["claim_holds"] is None
        assert response.data["predicate_error"] is None

    @pytest.mark.parametrize(
        ("predicate", "message"),
        [
            ("result > 0 && x", "must be a Python expression"),
            ("result > y", "unknown name: y"),
            ("len(result) > 0", "TypeError: "),
        ],
    )
    def test_a_predicate_that_fails_is_reported(self, admin_client, predicate, message):
        """Never judged by the words of a claim, as grading falls back to."""
        response, _ = self.check(
            admin_client, {"ok": True, "result": -1}, claim_predicate=predicate
        )
        assert response.status_code == 200
        assert response.data["claim_holds"] is None
        assert message in response.data["predicate_error"]

    def test_containers_reach_the_client_as_json(self, admin_client):
        response, _ = self.check(
            admin_client,
            {"ok": True, "result": (1, {2: "a"})},
            claim_predicate="isinstance(result, tuple)",
        )
        assert response.data["claim_holds"] is True
        assert response.data["result"] == [1, {"2": "a"}]

    @pytest.mark.parametrize(
        ("outcome", "message"),
        [
            (("ValueError", "too small"), "ValueError: too small"),
            (("FunctionNotFound", "f"), "does not define a function named 'f'"),
            (("Timeout", "Oracle exceeded the 3s time limit."), "time limit"),
        ],
    )
    def test_a_function_that_does_not_return(self, admin_client, outcome, message):
        error_type, error = outcome
        response, _ = self.check(
            admin_client, {"ok": False, "error_type": error_type, "error": error}
        )
        assert response.status_code == 200
        assert response.data["ok"] is False
        assert message in response.data["error"]

    def test_the_author_sees_the_compilers_message(self, admin_client):
        outcome = {"ok": False, "error_type": "CompileError", "error": "No."}
        with patch(COMPILE_CHECK, return_value="line 1: ';' expected"):
            response, _ = self.check(admin_client, outcome, **JAVA)
        assert response.data["ok"] is False
        assert "';' expected" in response.data["error"]

    def test_java_checks_what_the_function_received(self, admin_client):
        """JSON.stringify writes the double 2**60 as 1152921504606847000."""
        response, call = self.check(
            admin_client,
            {"ok": True, "result": 2.0**60},
            **JAVA,
            function_signature="def f(x: float) -> float:",
            claim_predicate="result == x",
            inputs={"x": 1152921504606847000},
        )
        assert response.data["claim_holds"] is True
        assert call.call_args.kwargs["language"] == "java"

    @pytest.mark.parametrize(
        "overrides",
        [
            {"function_signature": ""},
            {"reference_solution": " "},
            {"reference_solution": 5},
            {"inputs": None},
            {"inputs": [0]},
            {"inputs": {}},
            {"inputs": {"x": "0"}},
            {"inputs": {"x": 0, "y": 1}},
            {"programming_language": "cobol"},
        ],
    )
    def test_a_request_that_cannot_be_used(self, admin_client, overrides):
        response, call = self.check(admin_client, **overrides)
        assert response.status_code == 400
        assert response.data["error"]
        call.assert_not_called()

    def test_a_language_that_is_not_enabled(self, admin_client, settings):
        settings.ENABLED_PROGRAMMING_LANGUAGES = ["python"]
        response, call = self.check(admin_client, **JAVA)
        assert response.status_code == 400
        call.assert_not_called()

    def test_a_python_reference_runs(self, admin_client, settings):
        settings.ORACLE_TRANSPORT = "process"
        response = admin_client.post(self.URL, claim(), format="json")
        assert response.data == {
            "ok": True,
            "result": 0,
            "claim_holds": False,
            "predicate_error": None,
        }
        assert not RefuteProblem.objects.exists()
