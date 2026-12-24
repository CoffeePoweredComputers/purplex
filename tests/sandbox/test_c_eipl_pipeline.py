"""A C EiPL submission through the pipeline, in the real sandbox.

Runs ``execute_eipl_pipeline`` eagerly against a real pooled Docker service on
the image built by ``python manage.py build_sandbox_image``. Either the LLM's
answer is fixed (five C versions: correct ones, a wrong one and ones that do
not compile), or the mock LLM answers; each version is compiled and run in the
sandbox. Marked ``docker_sandbox``: skipped without Docker or the image.
"""

import time
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.cache import cache
from django.test import override_settings

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.services.ai_generation_service import (
    AITestGenerationService,
)
from purplex.problems_app.services.docker_execution_service import (
    DockerExecutionService,
)
from purplex.problems_app.services.segmentation_service import SegmentationService
from purplex.problems_app.tasks.pipeline import execute_eipl_pipeline
from purplex.submissions.models import CodeVariation, TestExecution
from tests.factories import (
    EiplProblemFactory,
    SubmissionFactory,
    TestCaseFactory,
    UserFactory,
    UserProfileFactory,
)
from tests.sandbox.test_java_sandbox import PRODUCTION_LIMITS

pytestmark = [pytest.mark.docker_sandbox, pytest.mark.django_db]

PIPELINE_MODULE = "purplex.problems_app.tasks.pipeline"

SIGNATURE = "def countEvens(nums: list[int]) -> int"
REFERENCE = (
    "int countEvens(const int* nums, int nums_len) {\n"
    "    int count = 0;\n"
    "    for (int i = 0; i < nums_len; i++) {\n"
    "        if (nums[i] % 2 == 0) {\n"
    "            count++;\n"
    "        }\n"
    "    }\n"
    "    return count;\n"
    "}\n"
)
WITH_HELPER = (
    "#include <stdbool.h>\n"
    "\n"
    "static bool is_even(int n) {\n"
    "    return n % 2 == 0;\n"
    "}\n"
    "\n"
    "int countEvens(const int* nums, int nums_len) {\n"
    "    int count = 0;\n"
    "    for (int i = 0; i < nums_len; i++) count += is_even(nums[i]);\n"
    "    return count;\n"
    "}"
)
WRONG = (
    "int countEvens(const int* nums, int nums_len) {\n"
    "    int count = 0;\n"
    "    for (int i = 0; i < nums_len; i++) if (nums[i] > 0) count++;\n"
    "    return count;\n"
    "}"
)
NO_SEMICOLON = (
    "int countEvens(const int* nums, int nums_len) {\n"
    "    int count = 0\n"
    "    for (int i = 0; i < nums_len; i++) if (nums[i] % 2 == 0) count++;\n"
    "    return count;\n"
    "}"
)
WITH_MAIN = (
    "int countEvens(const int* nums, int nums_len) {\n"
    "    int count = 0;\n"
    "    for (int i = 0; i < nums_len; i++) if (nums[i] % 2 == 0) count++;\n"
    "    return count;\n"
    "}\n"
    "\n"
    "int main(void) {\n"
    "    return 0;\n"
    "}"
)
LLM_ANSWER = (
    "Here are five implementations of countEvens.\n\n"
    f"```c\n{REFERENCE}```\n\n"
    "This one uses a helper:\n\n"
    f"```C\n{WITH_HELPER}\n```\n\n"
    f"```c\n{WRONG}\n```\n\n"
    f"```c\n{NO_SEMICOLON}\n```\n\n"
    f"```c\n{WITH_MAIN}\n```\n\n"
    "Each version returns how many values are even."
)


@pytest.fixture(scope="module")
def service():
    try:
        import docker

        client = docker.from_env()
        client.ping()
    except Exception as error:  # noqa: BLE001 - any failure means no Docker
        pytest.skip(f"Docker is not available: {error}")
    image = settings.CODE_EXECUTION["DOCKER_IMAGE"]
    try:
        client.images.get(image)
    except docker.errors.ImageNotFound:
        pytest.skip(f"Sandbox image {image} is missing (build_sandbox_image)")
    finally:
        client.close()

    # Five pooled containers, one per version, as in production.
    limits = {**PRODUCTION_LIMITS, "POOL_SIZE": 5}
    with patch.dict(settings.CODE_EXECUTION, limits):
        svc = DockerExecutionService()
    yield svc
    svc.close()


@pytest.fixture
def submit(service):
    """Submit a description of a C EiPL problem; the LLM answer is given."""
    cache.clear()
    problem = EiplProblemFactory(
        c=True,
        is_active=True,
        function_name="countEvens",
        function_signature=SIGNATURE,
        reference_solution=REFERENCE,
    )
    TestCaseFactory(problem=problem, inputs=[[1, 2, 3, 4]], expected_output=2, order=0)
    TestCaseFactory(
        problem=problem,
        inputs=[[-2, 0, 7]],
        expected_output=2,
        is_hidden=True,
        order=1,
    )

    def run(llm_answer=None):
        user = UserFactory()
        UserProfileFactory(user=user)
        submission = SubmissionFactory(
            user=user,
            problem=problem,
            submission_type="eipl",
            raw_input="It counts how many numbers in the array are even.",
        )
        call_ai = (
            patch.object(AITestGenerationService, "_call_ai", return_value=llm_answer)
            if llm_answer is not None
            else patch.object(
                AITestGenerationService,
                "_call_ai",
                autospec=True,
                side_effect=AITestGenerationService._call_ai,
            )
        )
        with (
            override_settings(
                USE_MOCK_OPENAI=True, PRIVACY_ENABLE_AI_CONSENT_GATE=False
            ),
            patch(
                "purplex.problems_app.services.docker_service_factory"
                ".get_shared_docker_service",
                return_value=service,
            ),
            patch(f"{PIPELINE_MODULE}.publish_progress"),
            patch(f"{PIPELINE_MODULE}.publish_completion"),
            patch.object(SegmentationService, "_log_segmentation_debug"),
            patch.object(SegmentationService, "_log_segmentation_result"),
            call_ai,
        ):
            started = time.monotonic()
            outcome = execute_eipl_pipeline.apply(
                args=[
                    problem.id,
                    submission.raw_input,
                    user.id,
                    submission.problem_set_id,
                    None,
                    str(submission.submission_id),
                ],
                throw=False,
            )
            elapsed = time.monotonic() - started
        assert outcome.successful(), outcome.result
        submission.refresh_from_db()
        return outcome.result, submission, elapsed

    yield run
    cache.clear()


def variations_of(submission):
    return list(
        CodeVariation.objects.filter(submission=submission).order_by("variation_index")
    )


class TestCEiplPipeline:
    def test_correct_wrong_and_non_compiling_versions(self, submit):
        result, submission, elapsed = submit(LLM_ANSWER)

        variations = variations_of(submission)
        assert [v.generated_code for v in variations] == [
            REFERENCE.strip(),
            WITH_HELPER,
            WRONG,
            NO_SEMICOLON,
            WITH_MAIN,
        ]
        # Two correct versions (one with a helper), one wrong, two that do
        # not compile: graded, not a pipeline error.
        assert [v.tests_passed for v in variations] == [2, 2, 0, 0, 0]
        assert [v.tests_total for v in variations] == [2, 2, 2, 2, 2]
        assert result["score"] == 40
        assert result["is_correct"] is False
        assert submission.programming_language == "c"
        assert result["result"]["programming_language"] == "c"

        wrong = TestExecution.objects.filter(code_variation=variations[2]).order_by(
            "execution_order"
        )
        assert [e.actual_output for e in wrong] == [4, 1]
        assert all(e.error_message in ("", None) for e in wrong)

        no_semicolon = TestExecution.objects.filter(code_variation=variations[3])
        for execution in no_semicolon:
            assert execution.error_message.startswith(
                "Compilation failed:\nsolution.c:3:5: error: expected"
            )
        with_main = TestExecution.objects.filter(code_variation=variations[4])
        for execution in with_main:
            assert "Remove the main function" in execution.error_message

        # The student gets the visible test's row and the hidden one's count.
        first = result["result"]["test_results"][0]
        assert [row["function_call"] for row in first["results"]] == [
            "countEvens({1, 2, 3, 4})",
        ]
        assert first["hidden_tests"] == {"passed": 1, "total": 1}
        staff = get_handler("eipl").serialize_result(submission, show_hidden=True)
        assert [
            row["function_call"] for row in staff["test_results"][0]["results"]
        ] == [
            "countEvens({1, 2, 3, 4})",
            "countEvens({-2, 0, 7})",
        ]
        # Wall time for reference. Run eagerly without gevent's monkey-patching,
        # the five versions run one after another; a gevent worker overlaps them.
        print(f"C EiPL pipeline with five versions took {elapsed:.1f} s")

    def test_mock_llm_end_to_end(self, submit):
        result, submission, elapsed = submit()

        variations = variations_of(submission)
        assert len(variations) == 5
        assert all(v.tests_passed == 2 for v in variations)
        assert result["score"] == 100
        assert result["is_correct"] is True
        assert submission.segmentation.segment_count >= 1
        print(f"C EiPL pipeline with the mock LLM took {elapsed:.1f} s")
