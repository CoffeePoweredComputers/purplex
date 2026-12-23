"""Probeable Code and Probeable Spec submissions in Java and C, in the sandbox.

Runs the two Celery pipelines eagerly on real containers: the student's code
(Probeable Code) or the one version the LLM wrote from the explanation
(Probeable Spec; the answer is given) is compiled, run and graded on the host.
Python runs the same way, as the reference. See test_java_sandbox.py for how
these tests are selected.
"""

from unittest.mock import patch

import pytest
from django.core.cache import cache

from purplex.problems_app.languages.base import HIDDEN_SIGNATURE_MISMATCH
from purplex.problems_app.services.ai_generation_service import (
    AITestGenerationService,
)
from purplex.problems_app.services.probe_service import ProbeService
from purplex.problems_app.services.segmentation_service import SegmentationService
from purplex.problems_app.tasks.pipeline import (
    execute_eipl_pipeline,
    execute_probeable_code_pipeline,
)
from purplex.submissions.models import CodeVariation
from tests.factories import (
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    SubmissionFactory,
    TestCaseFactory,
    UserFactory,
    UserProfileFactory,
)

pytestmark = [
    pytest.mark.docker_sandbox,
    pytest.mark.django_db,
    pytest.mark.usefixtures("docker_oracle"),
]

PIPELINE = "purplex.problems_app.tasks.pipeline"
SIGNATURE = "def anyAbove(xs: list[int], limit: int) -> bool"
EXPLANATION = "It says whether any number is above the limit."
# inputs, expected; in order
CASES = [([[1, 9], 5], True), ([[1, 5], 5], False), ([[], 0], False)]

ALL_LANGUAGES = ["python", "java", "c"]
CORRECT = {
    "python": (
        "def anyAbove(xs, limit):\n"
        "    for x in xs:\n        if x > limit:\n            return True\n"
        "    return False\n"
    ),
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
# Wrong for the second test only.
WRONG = {key: code.replace("> limit", ">= limit") for key, code in CORRECT.items()}
CALLS = {
    "python": ["anyAbove([1, 9], 5)", "anyAbove([1, 5], 5)", "anyAbove([], 0)"],
    "java": ["anyAbove({1, 9}, 5)", "anyAbove({1, 5}, 5)", "anyAbove({}, 0)"],
    "c": ["anyAbove({1, 9}, 5)", "anyAbove({1, 5}, 5)", "anyAbove({}, 0)"],
}
FENCE = {"python": "python", "java": "java", "c": "c"}


@pytest.fixture
def run(settings):
    """Submit ``raw_input`` to a new problem and grade it."""
    settings.USE_MOCK_OPENAI = True
    settings.PRIVACY_ENABLE_AI_CONSENT_GATE = False
    cache.clear()

    def submit(factory, language, raw_input, llm_answer=None, **fields):
        traits = {} if language == "python" else {language: True}
        problem = factory(
            **traits,
            is_active=True,
            function_name="anyAbove",
            function_signature=SIGNATURE,
            reference_solution=CORRECT[language],
            **fields,
        )
        for order, (inputs, expected) in enumerate(CASES):
            TestCaseFactory(
                problem=problem, inputs=inputs, expected_output=expected, order=order
            )
        user = UserFactory()
        UserProfileFactory(user=user)
        submission = SubmissionFactory(
            user=user,
            problem=problem,
            submission_type=problem.problem_type,
            raw_input=raw_input,
        )
        task = (
            execute_probeable_code_pipeline
            if factory is ProbeableCodeProblemFactory
            else execute_eipl_pipeline
        )
        call_ai = AITestGenerationService._call_ai
        with (
            patch(f"{PIPELINE}.publish_progress"),
            patch(f"{PIPELINE}.publish_completion"),
            patch.object(ProbeService, "record_submission"),
            patch.object(SegmentationService, "_log_segmentation_debug"),
            patch.object(SegmentationService, "_log_segmentation_result"),
            patch.object(
                AITestGenerationService,
                "_call_ai",
                autospec=True,
                side_effect=call_ai
                if llm_answer is None
                else lambda *args, **kwargs: llm_answer,
            ),
        ):
            outcome = task.apply(
                args=[
                    problem.id,
                    raw_input,
                    user.id,
                    submission.problem_set_id,
                    None,
                    str(submission.submission_id),
                ],
                throw=False,
            )
        assert outcome.successful(), outcome.result
        submission.refresh_from_db()
        return outcome.result, submission

    yield submit
    cache.clear()


def ladder(result):
    [entry] = result["result"]["test_results"]
    return entry


def rows(entry):
    return [
        (row["function_call"], row["isSuccessful"], row["actual_output"])
        for row in entry["test_results"]
    ]


def as_answer(language, code):
    return f"Here is the function:\n\n```{FENCE[language]}\n{code}```\n"


@pytest.mark.parametrize("language", ALL_LANGUAGES)
class TestProbeableCode:
    def test_correct(self, run, language):
        code = CORRECT[language]
        result, submission = run(ProbeableCodeProblemFactory, language, code)
        entry = ladder(result)
        assert rows(entry) == [
            (call, True, expected)
            for call, (_, expected) in zip(CALLS[language], CASES, strict=True)
        ]
        assert (entry["testsPassed"], entry["totalTests"]) == (3, 3)
        assert result["score"] == submission.score == 100
        assert result["is_correct"] is True
        assert submission.programming_language == language

    def test_wrong_answer_stops_at_the_first_failure(self, run, language):
        result, _ = run(ProbeableCodeProblemFactory, language, WRONG[language])
        entry = ladder(result)
        assert rows(entry) == [
            (CALLS[language][0], True, True),
            (CALLS[language][1], False, True),
        ]
        assert (entry["testsPassed"], entry["lockedCount"]) == (2, 1)
        assert result["score"] == 66
        assert result["is_correct"] is False


@pytest.mark.parametrize("language", ["java", "c"])
class TestProbeableCodeCompiled:
    def test_compile_error_is_graded_and_shown(self, run, language):
        code = CORRECT[language].replace("return false;", "return false")
        result, submission = run(ProbeableCodeProblemFactory, language, code)
        entry = ladder(result)
        assert (entry["testsPassed"], entry["totalTests"]) == (0, 3)
        [row] = entry["test_results"]
        assert row["error"].startswith("Compilation failed:")
        assert "error:" in row["error"]
        assert result["score"] == 0
        assert submission.execution_status == "completed"

    WRONG_TYPES = {
        "java": "public static int anyAbove(String xs, int limit) { return 1; }",
        "c": "int anyAbove(char *xs, int limit) { return 1; }",
    }

    def test_compile_error_does_not_state_a_hidden_signature(self, run, language):
        code = self.WRONG_TYPES[language]
        result, _ = run(
            ProbeableCodeProblemFactory, language, code, show_function_signature=False
        )
        [row] = ladder(result)["test_results"]
        assert HIDDEN_SIGNATURE_MISMATCH in row["error"]
        for declared in ("boolean", "bool", "int[]", "const int"):
            assert declared not in row["error"]

        result, _ = run(ProbeableCodeProblemFactory, language, code)
        [row] = ladder(result)["test_results"]
        assert "Your function must have the signature" in row["error"]

    def test_infinite_loop(self, run, language):
        looping = {
            "java": (
                "public static boolean anyAbove(int[] xs, int limit) {\n"
                "    while (limit < 100) { }\n    return true;\n}\n"
            ),
            "c": (
                "bool anyAbove(const int* xs, int xs_len, int limit) {\n"
                "    while (limit < 100) { }\n    return true;\n}\n"
            ),
        }[language]
        result, _ = run(ProbeableCodeProblemFactory, language, looping)
        assert result["score"] == 0
        [row] = ladder(result)["test_results"]
        assert "time" in row["error"].lower()


@pytest.mark.parametrize("language", ALL_LANGUAGES)
class TestProbeableSpec:
    @pytest.mark.parametrize("correct", [True, False])
    def test_the_generated_version_is_graded(self, run, language, correct):
        code = (CORRECT if correct else WRONG)[language]
        result, submission = run(
            ProbeableSpecProblemFactory,
            language,
            EXPLANATION,
            as_answer(language, code),
        )
        variation = CodeVariation.objects.get(submission=submission)
        assert variation.generated_code == code.strip()
        assert result["result"]["student_code"].strip() == code.strip()
        assert result["result"]["explanation"] == EXPLANATION
        assert result["score"] == (100 if correct else 66)
        visible = ladder(result)["test_results"]
        assert len(visible) == (3 if correct else 2)
        assert visible[0]["function_call"] == CALLS[language][0]

    def test_mock_llm(self, run, language):
        """The dev mock answers with the reference solution, as in E2E."""
        result, submission = run(ProbeableSpecProblemFactory, language, EXPLANATION)
        assert CodeVariation.objects.filter(submission=submission).count() == 1
        assert result["score"] == 100


@pytest.mark.parametrize("language", ["java", "c"])
def test_spec_version_that_does_not_compile(run, language):
    code = CORRECT[language].replace("return false;", "return false")
    result, _ = run(
        ProbeableSpecProblemFactory,
        language,
        EXPLANATION,
        as_answer(language, code),
    )
    assert result["score"] == 0
    [row] = ladder(result)["test_results"]
    assert row["error"].startswith("Compilation failed:")
