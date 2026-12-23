"""Probeable Code, Probeable Spec and Refute in Java and C, through the API.

``OracleService.call`` is patched: these tests cover what surrounds it (what is
passed to it, what is refused before it, what the student is shown after it).
The real sandbox runs are in ``tests/sandbox``.
"""

import json
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.languages import LANGUAGES
from purplex.problems_app.serializers import AdminRefuteProblemSerializer
from purplex.problems_app.services import test_grading
from purplex.problems_app.services.probe_service import ProbeService
from purplex.problems_app.services.segmentation_service import SegmentationService
from purplex.problems_app.tasks.pipeline import (
    execute_debug_fix_pipeline,
    execute_eipl_pipeline,
    execute_probeable_code_pipeline,
)
from purplex.submissions.models import Submission, TestExecution
from tests.factories import (
    DebugFixProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetMembershipFactory,
    RefuteProblemFactory,
    SubmissionFactory,
    TestCaseFactory,
    UserFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

ORACLE_CALL = "purplex.problems_app.services.oracle_service.OracleService.call"
COMPILE_CHECK = (
    "purplex.problems_app.services.oracle_service.OracleService.compile_error"
)
PIPELINE = "purplex.problems_app.tasks.pipeline"
COMPILER_TEXT = "Solution.java:2: error: ';' expected\n    return SECRET * 7"

both_languages = pytest.mark.parametrize("language", ["java", "c"])
probeable_factories = pytest.mark.parametrize(
    "factory",
    [ProbeableCodeProblemFactory, ProbeableSpecProblemFactory],
    ids=["probeable_code", "probeable_spec"],
)


@pytest.fixture(autouse=True)
def compiled_languages_enabled(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]
    cache.clear()


@pytest.fixture(autouse=True)
def compile_check():
    """The check of a Refute reference on save: everything compiles."""
    with patch(COMPILE_CHECK, return_value=None) as check:
        yield check


@pytest.fixture
def unlimited():
    """Probe counters live in Redis; keep this module out of it."""
    with (
        patch.object(ProbeService, "_get_probe_count", return_value=0),
        patch.object(
            ProbeService, "_get_submission_count_since_refill", return_value=0
        ),
        patch.object(ProbeService, "_record_probe") as record,
    ):
        yield record


def compiled(factory, language, **kwargs):
    return factory(**{language: True, "is_active": True, **kwargs})


def probe(client, problem, args):
    return client.post(
        f"/api/problems/{problem.slug}/probe/", {"input": args}, format="json"
    )


def try_counterexample(client, problem, args):
    return client.post(
        f"/api/problems/{problem.slug}/test-counterexample/",
        {"input": args},
        format="json",
    )


def submit(client, problem, raw_input):
    membership = ProblemSetMembershipFactory(problem=problem)
    return client.post(
        "/api/submit/",
        {
            "problem_slug": problem.slug,
            "problem_set_slug": membership.problem_set.slug,
            "raw_input": raw_input,
        },
        format="json",
    )


# --- Authoring -----------------------------------------------------------------

SOURCES = {
    "java": "public static int add(int a, int b) {\n    return a + b;\n}\n",
    "c": "int add(int a, int b) {\n    return a + b;\n}\n",
}


def payload(problem_type, language, **overrides):
    data = {
        "problem_type": problem_type,
        "title": f"Add {problem_type} {language}",
        "programming_language": language,
        "function_signature": "def add(a: int, b: int) -> int",
        "reference_solution": SOURCES[language],
    }
    if problem_type == "refute":
        data["claim_text"] = "add always returns a positive number"
        data["claim_predicate"] = "result > 0 and a <= 100"
        data["expected_counterexample"] = {"a": -1, "b": 0}
    else:
        data["test_cases"] = [{"inputs": [1, 2], "expected_output": 3}]
    data.update(overrides)
    return data


@both_languages
class TestAuthoring:
    @pytest.mark.parametrize(
        "problem_type", ["probeable_code", "probeable_spec", "refute"]
    )
    @pytest.mark.parametrize(
        "client_name, url",
        [
            ("admin_client", "/api/admin/problems/"),
            ("instructor_client", "/api/instructor/problems/"),
        ],
        ids=["admin", "instructor"],
    )
    def test_created(self, request, client_name, url, problem_type, language):
        client = request.getfixturevalue(client_name)
        response = client.post(url, payload(problem_type, language), format="json")
        assert response.status_code == 201, response.data
        assert response.data["programming_language"] == language
        if problem_type != "refute":
            assert response.data["function_name"] == "add"

    @pytest.mark.parametrize(
        "problem_type", ["probeable_code", "probeable_spec", "refute"]
    )
    @pytest.mark.parametrize(
        "signature",
        [
            "def add(a: dict[str, int], b: int) -> int",
            "def add(a: list[list[int]], b: int) -> int",
            "def add(a, b: int) -> int",
            "def add(a: int, b: int)",
            "def add(a: int, b: int) -> tuple[int, int]",
        ],
    )
    def test_only_portable_types(self, admin_client, problem_type, language, signature):
        response = admin_client.post(
            "/api/admin/problems/",
            payload(problem_type, language, function_signature=signature),
            format="json",
        )
        assert response.status_code == 400
        assert "function_signature" in response.data

    def test_refute_reference_must_define_the_function(self, admin_client, language):
        response = admin_client.post(
            "/api/admin/problems/",
            payload("refute", language, reference_solution=SOURCES[language].upper()),
            format="json",
        )
        assert response.status_code == 400
        assert "must define the" in str(response.data["reference_solution"])

    def test_refute_reference_must_compile(self, admin_client, language, compile_check):
        """Nothing else runs it before a student does: Refute has no tests."""
        compile_check.return_value = COMPILER_TEXT
        response = admin_client.post(
            "/api/admin/problems/", payload("refute", language), format="json"
        )
        assert response.status_code == 400
        [message] = response.data["reference_solution"]
        assert "does not compile" in message
        assert COMPILER_TEXT in message
        compile_check.assert_called_once_with(
            SOURCES[language].strip(),
            "add",
            language=language,
            signature="def add(a: int, b: int) -> int",
        )

    @pytest.mark.parametrize("problem_type", ["probeable_code", "probeable_spec"])
    def test_other_types_are_not_compiled_on_save(
        self, admin_client, language, compile_check, problem_type
    ):
        response = admin_client.post(
            "/api/admin/problems/", payload(problem_type, language), format="json"
        )
        assert response.status_code == 201
        compile_check.assert_not_called()

    @pytest.mark.parametrize(
        "predicate, message",
        [
            ("result > 0 && a < 5", "must be a Python expression"),
            ("return result > 0;", "must be a Python expression"),
            ("result == true", "unknown name: true"),
            ("result > c", "unknown name: c"),
        ],
    )
    def test_claim_predicate_is_python(
        self, admin_client, language, predicate, message
    ):
        response = admin_client.post(
            "/api/admin/problems/",
            payload("refute", language, claim_predicate=predicate),
            format="json",
        )
        assert response.status_code == 400
        assert message in str(response.data["claim_predicate"])

    @pytest.mark.parametrize(
        "predicate",
        [
            "",
            "result == a + b",
            "isinstance(result, int) and abs(result) < 10",
            "all(n > 0 for n in [result])",
            "(lambda n: n > 0)(result)",
        ],
    )
    def test_claim_predicate_accepted(self, admin_client, language, predicate):
        response = admin_client.post(
            "/api/admin/problems/",
            payload("refute", language, claim_predicate=predicate),
            format="json",
        )
        assert response.status_code == 201, response.data

    @pytest.mark.parametrize(
        "counterexample, message",
        [
            ({"a": 2**31, "b": 0}, "does not fit in a 32-bit int"),
            ({"a": "1", "b": 0}, "must be an int"),
            ({"a": 1}, "Missing required parameters: b"),
            ([1, 2], "Must be an object"),
        ],
    )
    def test_known_counterexample_fits_the_signature(
        self, admin_client, language, counterexample, message
    ):
        response = admin_client.post(
            "/api/admin/problems/",
            payload("refute", language, expected_counterexample=counterexample),
            format="json",
        )
        assert response.status_code == 400
        assert message in str(response.data["expected_counterexample"])


class TestAuthoringPython:
    """Python problems get none of the new authoring checks."""

    def test_refute_is_not_checked(self, admin_client):
        response = admin_client.post(
            "/api/admin/problems/",
            {
                "problem_type": "refute",
                "title": "Python refute",
                "function_signature": "f(x)",
                "reference_solution": "def f(x):\n    return x",
                "claim_text": "f always returns a positive number",
                "claim_predicate": "result > zero",
                "expected_counterexample": {"y": 1},
            },
            format="json",
        )
        assert response.status_code == 201, response.data

    def test_help_text_says_the_predicate_is_python(self):
        help_text = AdminRefuteProblemSerializer().fields["claim_predicate"].help_text
        assert help_text.startswith("Python expression")
        assert "whatever language" in help_text


# --- Probes --------------------------------------------------------------------


@both_languages
@probeable_factories
class TestProbe:
    def test_language_and_signature_reach_the_oracle(
        self, authenticated_client, unlimited, factory, language
    ):
        problem = compiled(factory, language)
        with patch(ORACLE_CALL, return_value={"ok": True, "result": 10}) as call:
            response = probe(authenticated_client, problem, {"x": 5})
        assert response.status_code == 200
        assert response.data["success"] is True
        assert response.data["result"] == 10
        call.assert_called_once_with(
            problem.reference_solution,
            problem.function_name,
            {"x": 5},
            language=language,
            signature="def " + problem.function_name + "(x: int) -> int",
            demo=False,
        )
        unlimited.assert_called_once()

    @pytest.mark.parametrize("value", [2**31, "5", True, 5.5, None])
    def test_values_that_do_not_fit_never_reach_the_oracle(
        self, authenticated_client, unlimited, factory, language, value
    ):
        problem = compiled(factory, language)
        with patch(ORACLE_CALL) as call:
            response = probe(authenticated_client, problem, {"x": value})
        assert response.status_code == 400
        assert response.data["error"].startswith("Parameter 'x' ")
        call.assert_not_called()
        unlimited.assert_not_called()

    @pytest.mark.parametrize("value", [2**31, "5", True])
    def test_hidden_signature_names_no_type(
        self, authenticated_client, unlimited, factory, language, value
    ):
        problem = compiled(factory, language, show_function_signature=False)
        response = probe(authenticated_client, problem, {"x": value})
        assert response.status_code == 400
        assert response.data["error"] == "That value is not valid for parameter 'x'"

    @pytest.mark.parametrize("shown", [True, False])
    @pytest.mark.parametrize("error_type", ["CompileError", "InvalidInput"])
    def test_failed_calls_are_safe_and_free(
        self, authenticated_client, unlimited, factory, language, shown, error_type
    ):
        problem = compiled(factory, language, show_function_signature=shown)
        error = COMPILER_TEXT if error_type == "CompileError" else "x: expected an int"
        outcome = {"ok": False, "error_type": error_type, "error": error}
        with patch(ORACLE_CALL, return_value=outcome):
            response = probe(authenticated_client, problem, {"x": 5})
        assert response.status_code == 200
        assert response.data["success"] is False
        assert "SECRET" not in response.data["error"]
        if not shown:
            assert "int" not in response.data["error"].replace("inputs", "")
        unlimited.assert_not_called()

    def test_config_withholds_types_only_when_hidden(self, factory, language):
        shown = compiled(factory, language)
        hidden = compiled(factory, language, show_function_signature=False)
        handler = get_handler(shown.problem_type)
        config = handler.get_problem_config(shown)["probe"]
        assert config["function_signature"] == shown.function_signature
        assert config["parameters"] == [{"name": "x", "type": "int"}]
        config = handler.get_problem_config(hidden)["probe"]
        assert config["function_signature"] is None
        assert config["parameters"] == [{"name": "x", "type": ""}]


# --- Refute --------------------------------------------------------------------


@both_languages
class TestRefute:
    def test_test_and_submit_call_the_same_function(
        self, authenticated_client, language
    ):
        problem = compiled(RefuteProblemFactory, language)
        with patch(ORACLE_CALL, return_value={"ok": True, "result": -10}) as call:
            tested = try_counterexample(authenticated_client, problem, {"x": -5})
            submitted = submit(authenticated_client, problem, '{"x": -5}')
        assert tested.status_code == 200
        assert tested.data == {
            "success": True,
            "result": -10,
            "claim_disproven": True,
            "error": None,
        }
        assert submitted.status_code == 200, submitted.data
        assert submitted.data["claim_disproven"] is True
        assert submitted.data["result_value"] == -10
        assert submitted.data["score"] == 100
        assert call.call_count == 2
        for made in call.call_args_list:
            assert made.args == (problem.reference_solution, "f", {"x": -5})
            assert made.kwargs == {
                "language": language,
                "signature": "def f(x: int) -> int",
                "demo": False,
            }

    @pytest.mark.parametrize("predicate", ["result == x", "result >= x"])
    def test_claim_is_checked_over_what_the_function_received(
        self, authenticated_client, language, predicate
    ):
        """JSON.stringify writes the double 2**60 as 1152921504606847000."""
        problem = compiled(
            RefuteProblemFactory,
            language,
            function_signature="def f(x: float) -> float",
            claim_predicate=predicate,
        )
        sent = 1152921504606847000
        with patch(ORACLE_CALL, return_value={"ok": True, "result": 2.0**60}):
            tested = try_counterexample(authenticated_client, problem, {"x": sent})
            submitted = submit(authenticated_client, problem, f'{{"x": {sent}}}')
        assert tested.data["claim_disproven"] is False
        assert submitted.data["claim_disproven"] is False
        assert submitted.data["score"] == 0

    @pytest.mark.parametrize("value", ["2147483648", '"5"', "true", "5.5", "null"])
    def test_submit_refuses_what_test_refuses(
        self, authenticated_client, language, value
    ):
        """Issue #163: the graded path used to skip the value check."""
        problem = compiled(RefuteProblemFactory, language)
        with patch(ORACLE_CALL) as call:
            tested = try_counterexample(
                authenticated_client, problem, {"x": json.loads(value)}
            )
            submitted = submit(authenticated_client, problem, f'{{"x": {value}}}')
        assert tested.status_code == submitted.status_code == 400
        assert submitted.data["error"] == tested.data["error"]
        call.assert_not_called()
        assert not Submission.objects.exists()

    @pytest.mark.parametrize(
        "error_type", ["CompileError", "InvalidInput", "SandboxError", "Busy"]
    )
    def test_attempt_is_not_graded_when_nothing_was_learned(
        self, authenticated_client, language, error_type
    ):
        problem = compiled(RefuteProblemFactory, language)
        outcome = {"ok": False, "error_type": error_type, "error": COMPILER_TEXT}
        with patch(ORACLE_CALL, return_value=outcome):
            tested = try_counterexample(authenticated_client, problem, {"x": 1})
            submitted = submit(authenticated_client, problem, '{"x": 1}')
        assert tested.data["success"] is False
        assert "score" not in submitted.data
        assert Submission.objects.get().execution_status == "pending"
        if error_type == "CompileError":
            assert "SECRET" not in str(tested.data) + str(submitted.data)

    def test_runtime_error_is_a_graded_miss(self, authenticated_client, language):
        problem = compiled(RefuteProblemFactory, language)
        outcome = {"ok": False, "error_type": "RuntimeError", "error": "It crashed"}
        with patch(ORACLE_CALL, return_value=outcome):
            response = submit(authenticated_client, problem, '{"x": 1}')
        assert response.data["execution_success"] is False
        assert response.data["execution_error"] == "It crashed"
        assert response.data["score"] == 0

    def test_config(self, language):
        problem = compiled(
            RefuteProblemFactory,
            language,
            function_signature="def count(xs: list[int], on: bool) -> int",
        )
        config = get_handler("refute").get_problem_config(problem)
        assert config["display"]["function_name"] == "count"
        assert config["input"]["parameters"] == [
            {"name": "xs", "type": "list[int]"},
            {"name": "on", "type": "bool"},
        ]
        assert config["input"]["placeholder"] == '{"xs": [], "on": true}'


class TestPythonRefuteGradedPath:
    def test_wrong_type_is_refused_like_the_test_endpoint(self, authenticated_client):
        problem = RefuteProblemFactory(is_active=True)
        response = submit(authenticated_client, problem, '{"x": "abc"}')
        assert response.status_code == 400
        assert response.data["error"] == "Parameter 'x' must be an int"
        assert not Submission.objects.exists()

    @pytest.mark.parametrize("number", ["NaN", "Infinity", "1e999"])
    def test_non_finite_numbers_are_not_graded(self, authenticated_client, number):
        """NaN used to score 100: "result >= x" is False for it."""
        problem = RefuteProblemFactory(
            is_active=True,
            function_signature="def f(x: float) -> float",
            reference_solution="def f(x):\n    return x if x > 0 else 0.0",
            claim_predicate="result >= x",
        )
        response = submit(authenticated_client, problem, f'{{"x": {number}}}')
        assert response.status_code == 400, response.data
        assert not Submission.objects.exists()
        tested = authenticated_client.post(
            f"/api/problems/{problem.slug}/test-counterexample/",
            data=f'{{"input": {{"x": {number}}}}}',
            content_type="application/json",
        )
        assert tested.status_code == 400


# --- Submission pipelines --------------------------------------------------------


def grading_sandbox(language):
    """A sandbox that grades on the host, as the real one does."""

    def test_solution(code, function_name, test_cases, **kwargs):
        records = {
            i: {"value": case["expected_output"]} for i, case in enumerate(test_cases)
        }
        return test_grading.grade(
            test_cases, records, function_name, LANGUAGES[language].format_value
        )

    service = MagicMock()
    service.test_solution.side_effect = test_solution
    return service


def run_pipeline(task, problem, raw_input, service, settings):
    settings.USE_MOCK_OPENAI = True
    settings.PRIVACY_ENABLE_AI_CONSENT_GATE = False
    user = UserFactory()
    UserProfileFactory(user=user)
    submission = SubmissionFactory(
        user=user,
        problem=problem,
        submission_type=problem.problem_type,
        raw_input=raw_input,
    )
    with (
        patch(f"{PIPELINE}.SharedDockerServiceContext") as context,
        patch(f"{PIPELINE}.publish_progress"),
        patch(f"{PIPELINE}.publish_completion"),
        patch.object(ProbeService, "record_submission"),
        patch.object(SegmentationService, "_log_segmentation_debug"),
        patch.object(SegmentationService, "_log_segmentation_result"),
    ):
        context.return_value.__enter__.return_value = service
        outcome = task.apply(
            args=[
                problem.id,
                raw_input,
                user.id,
                None,
                None,
                str(submission.submission_id),
            ]
        )
    assert outcome.successful(), outcome.result
    return outcome.result


ANY_ABOVE = {
    "java": (
        "public static boolean anyAbove(int[] xs, int limit) {\n"
        "    for (int x : xs) {\n        if (x > limit) return true;\n    }\n"
        "    return false;\n}\n"
    ),
    "c": (
        "bool anyAbove(const int* xs, int xs_len, int limit) {\n"
        "    for (int i = 0; i < xs_len; i++) {\n"
        "        if (xs[i] > limit) return true;\n    }\n"
        "    return false;\n}\n"
    ),
}


@both_languages
class TestPipelines:
    SIGNATURE = "def anyAbove(xs: list[int], limit: int) -> bool"

    def problem(self, factory, language):
        problem = compiled(
            factory,
            language,
            function_name="anyAbove",
            function_signature=self.SIGNATURE,
            reference_solution=ANY_ABOVE[language],
        )
        TestCaseFactory(problem=problem, inputs=[[1, 9], 5], expected_output=True)
        return problem

    def assert_ran(self, service, result, language):
        kwargs = service.test_solution.call_args.kwargs
        assert kwargs["language"] == language
        assert kwargs["signature"] == self.SIGNATURE
        [entry] = result["result"]["test_results"]
        [row] = entry["test_results"]
        # The call is written in the problem's language, not Python's [1, 9].
        assert row["function_call"] == "anyAbove({1, 9}, 5)"
        assert entry["success"] is True
        assert result["score"] == 100

    def test_probeable_code_runs_student_code(self, language, settings):
        problem = self.problem(ProbeableCodeProblemFactory, language)
        code = "// mine\n" + ANY_ABOVE[language]
        service = grading_sandbox(language)
        result = run_pipeline(
            execute_probeable_code_pipeline, problem, code, service, settings
        )
        assert service.test_solution.call_args.args[0] == code
        self.assert_ran(service, result, language)

    @pytest.mark.parametrize("shown", [True, False])
    @pytest.mark.parametrize(
        ("factory", "task"),
        [
            (ProbeableCodeProblemFactory, execute_probeable_code_pipeline),
            (ProbeableSpecProblemFactory, execute_eipl_pipeline),
        ],
        ids=["probeable_code", "probeable_spec"],
    )
    def test_sandbox_is_told_when_the_signature_is_hidden(
        self, language, settings, factory, task, shown
    ):
        problem = self.problem(factory, language)
        problem.show_function_signature = shown
        problem.save()
        service = grading_sandbox(language)
        run_pipeline(task, problem, ANY_ABOVE[language], service, settings)
        assert service.test_solution.call_args.kwargs["reveal_signature"] is shown

    def test_probeable_spec_runs_one_generated_version(self, language, settings):
        problem = self.problem(ProbeableSpecProblemFactory, language)
        service = grading_sandbox(language)
        result = run_pipeline(
            execute_eipl_pipeline,
            problem,
            "It says whether any number is above the limit.",
            service,
            settings,
        )
        # The mock LLM answers a typed prompt with the reference solution.
        assert service.test_solution.call_count == 1
        assert "anyAbove(" in service.test_solution.call_args.args[0]
        assert result["result"]["student_code"].strip() == ANY_ABOVE[language].strip()
        self.assert_ran(service, result, language)


def test_python_rows_keep_the_python_call(settings):
    problem = ProbeableCodeProblemFactory(
        is_active=True, function_signature="def mystery(xs: list[bool]) -> bool"
    )
    TestCaseFactory(problem=problem, inputs=[[True, False]], expected_output=True)
    result = run_pipeline(
        execute_probeable_code_pipeline,
        problem,
        "def mystery(xs):\n    return any(xs)",
        grading_sandbox("python"),
        settings,
    )
    [entry] = result["result"]["test_results"]
    assert entry["test_results"][0]["function_call"] == "mystery([True, False])"


@pytest.mark.parametrize(
    ("record", "shown"),
    [({"value": None}, None), ({"value": ""}, ""), ({"error": "boom"}, "")],
    ids=["null", "empty-string", "error"],
)
@pytest.mark.parametrize(
    ("factory", "task"),
    [
        (ProbeableCodeProblemFactory, execute_probeable_code_pipeline),
        (ProbeableSpecProblemFactory, execute_eipl_pipeline),
        (DebugFixProblemFactory, execute_debug_fix_pipeline),
    ],
    ids=["probeable_code", "probeable_spec", "debug_fix"],
)
def test_a_returned_null_is_not_shown_as_an_empty_string(
    settings, factory, task, record, shown
):
    """'got ""' beside 'expected ""', marked as failed, explained nothing."""
    problem = factory(
        is_active=True,
        programming_language="java",
        function_name="label",
        function_signature="def label(x: int) -> str",
        reference_solution='public static String label(int x) { return ""; }',
    )
    TestCaseFactory(problem=problem, inputs=[1], expected_output="!")
    service = MagicMock()
    service.test_solution.side_effect = lambda code, name, cases, **kwargs: (
        test_grading.grade(cases, {0: record}, name)
    )
    code = "public static String label(int x) { return null; }"
    run_pipeline(task, problem, code, service, settings)
    [execution] = TestExecution.objects.all()
    assert execution.actual_output == shown
    assert execution.passed is False


def test_submission_detail_says_a_counterexample_was_right(admin_client):
    problem = RefuteProblemFactory(is_active=True)
    for right in (True, False):
        submission = SubmissionFactory(
            problem=problem,
            submission_type="refute",
            raw_input='{"x": -5}',
            is_correct=right,
        )
        response = admin_client.get(
            f"/api/admin/submissions/{submission.submission_id}/"
        )
        assert response.status_code == 200
        assert response.data["is_correct"] is right
