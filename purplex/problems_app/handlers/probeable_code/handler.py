"""
Probeable Code activity handler.

"Ask the Client": the statement is deliberately incomplete. Students ask the
client questions (probes: a call answered by the reference solution), then
write the code the client wants.

Flow:
1. Student sees the statement and the function signature
2. Student probes: enters input, gets output (sync API)
3. Probe limit enforced based on probe_mode; it never stops a submission
4. Student writes code that does what the client wants
5. Submit code (async): Tests against hidden test cases

Grading: Test pass rate
"""

import logging
from typing import TYPE_CHECKING, Any

from ...languages import language_for
from ...languages.signature import parse_function_signature
from ...probe_modes import REFILL_SECONDS_DEFAULT, probe_mode_of
from .. import register_handler
from ..authoring import (
    BASICS_WITH_DESCRIPTION,
    MEMORY_LIMIT,
    PROBES,
    SYSTEM_FIELDS,
    TESTS,
    Authoring,
    function_pane,
)
from ..base import (
    ActivityHandler,
    SubmissionOutcome,
    ValidationResult,
    enqueue,
)
from ..ladder import build_test_ladder

if TYPE_CHECKING:
    from purplex.problems_app.models import Problem
    from purplex.submissions.models import Submission

logger = logging.getLogger(__name__)


@register_handler("probeable_code")
class ProbeableCodeHandler(ActivityHandler):
    """Handler for Probeable Code problems."""

    MIN_CODE_LENGTH = 10
    MAX_CODE_LENGTH = 10000

    SUPPORTED_LANGUAGES = ("python", "java", "c")

    AUTHORING = Authoring(
        pane=function_pane(width=480, foot="try_question"),
        tabs=(BASICS_WITH_DESCRIPTION, TESTS, PROBES),
        not_authored={
            **SYSTEM_FIELDS,
            **MEMORY_LIMIT,
            "segmentation_config": "students write code; levels are not graded",
            "segmentation_threshold": "students write code; levels are not graded",
            "requires_highlevel_comprehension": (
                "students write code; levels are not graded"
            ),
        },
    )

    @property
    def type_name(self) -> str:
        return "probeable_code"

    # --- Input Validation ---

    def validate_input(self, raw_input: str, problem: "Problem") -> ValidationResult:
        """Validate student code submission input."""
        code = raw_input.strip()

        if len(code) < self.MIN_CODE_LENGTH:
            return ValidationResult(
                is_valid=False,
                error=f"Code must be at least {self.MIN_CODE_LENGTH} characters",
            )

        if len(code) > self.MAX_CODE_LENGTH:
            return ValidationResult(
                is_valid=False,
                error=f"Code must be under {self.MAX_CODE_LENGTH} characters",
            )

        syntax_error = language_for(problem).syntax_precheck(code)
        if syntax_error:
            return ValidationResult(is_valid=False, error=syntax_error)

        return ValidationResult(is_valid=True)

    # --- Grading ---

    def calculate_grade(self, submission: "Submission") -> str:
        """
        Calculate grade for Probeable Code submission.

        Simple binary grading: all tests pass = complete, otherwise incomplete.
        """
        if submission.passed_all_tests:
            return "complete"
        return "incomplete"

    def is_correct(self, submission: "Submission") -> bool:
        """Check if submission is correct (passes all tests)."""
        return submission.passed_all_tests

    # --- Completion Evaluation ---

    def evaluate_completion(self, submission: "Submission", problem: "Problem") -> str:
        """
        Evaluate completion status for progress tracking.

        For Probeable Code: Just correctness (no comprehension check).
        """
        if submission.passed_all_tests:
            return "complete"
        return "incomplete"

    # --- Data Extraction ---

    def extract_variations(self, submission: "Submission") -> list[str]:
        """
        Extract code from submission.

        Probeable Code has only one "variation" - the student's code.
        """
        if submission.processed_code:
            return [submission.processed_code]
        return []

    def extract_test_results(
        self,
        submission: "Submission",
        problem: "Problem",
        *,
        show_hidden: bool = False,
    ) -> list[dict[str, Any]]:
        """Transform test execution to the student-facing frontend format.

        Pass counts reflect every test, but only the rows up to and including
        the first visible failure are returned; the rest are reported as
        ``lockedCount`` (see ``truncate_to_first_failure``) and hidden tests
        as ``hidden_tests`` counts.
        """
        return build_test_ladder(submission, problem, show_hidden=show_hidden)

    def count_variations(self, submission: "Submission") -> int:
        """Count total variations (always 1 for Probeable Code)."""
        return 1 if submission.processed_code else 0

    def count_passing_variations(self, submission: "Submission") -> int:
        """Count variations that pass all tests (0 or 1)."""
        return 1 if submission.passed_all_tests else 0

    # --- API Configuration ---

    def get_problem_config(self, problem: "Problem") -> dict[str, Any]:
        """Return configuration for frontend rendering of Probeable Code problems."""
        from purplex.problems_app.services.probe_service import ProbeService

        # Get probe config from the problem model
        probe_mode = probe_mode_of(problem)
        max_probes = getattr(problem, "max_probes", 10)
        refill_seconds = getattr(problem, "refill_seconds", REFILL_SECONDS_DEFAULT)
        cooldown_attempts = getattr(problem, "cooldown_attempts", 3)
        cooldown_refill = getattr(problem, "cooldown_refill", 5)

        parameters = (
            parse_function_signature(problem.function_signature)
            if problem.function_signature
            else []
        )

        return {
            "display": {
                "show_reference_code": False,  # Don't show oracle code
                # Always: without the types a student cannot write a valid probe
                # or, in Java and C, code that compiles.
                "show_function_signature": True,
                "code_read_only": False,  # Code is editable
                "section_label": "Ask the client, then write the code",
            },
            "input": {
                "type": "probeable_code",
                "language": language_for(problem).key,
                "label": "Write your implementation",
                "min_length": self.MIN_CODE_LENGTH,
                "max_length": self.MAX_CODE_LENGTH,
            },
            "probe": {
                "enabled": True,
                "mode": probe_mode,
                "max_probes": max_probes,
                "refill_seconds": refill_seconds,
                "cooldown_attempts": cooldown_attempts,
                "cooldown_refill": cooldown_refill,
                "function_signature": problem.function_signature,
                "function_name": problem.function_name,
                "parameters": parameters,
                # Inputs only: the student has to ask to see the answer
                "default_input": ProbeService.default_question(problem),
            },
            "hints": {
                "available": [],  # No traditional hints for this type
                "enabled": False,
            },
            "feedback": {
                "show_variations": False,  # No LLM variations
                "show_segmentation": False,  # No comprehension analysis
                "show_test_results": True,
                "show_probe_history": True,  # Show past probe queries
            },
        }

    def serialize_result(
        self, submission: "Submission", *, show_hidden: bool = False
    ) -> dict[str, Any]:
        """Serialize submission result for API response."""
        result = {
            "student_code": submission.processed_code or "",
            "test_results": [],
        }

        # Serialize test results using extract_test_results
        if hasattr(submission, "problem") and submission.problem:
            result["test_results"] = self.extract_test_results(
                submission, submission.problem, show_hidden=show_hidden
            )

        return result

    def get_admin_config(self) -> dict[str, Any]:
        """Return admin UI configuration for Probeable Code problems."""
        return {
            "hidden_sections": ["mcq_options", "image_config", "buggy_code"],
            "required_fields": ["title", "function_signature", "reference_solution"],
            "optional_fields": [
                "description",
                "tags",
                "categories",
                "probe_mode",
                "max_probes",
                "refill_seconds",
                "cooldown_attempts",
                "cooldown_refill",
                "probe_first_reminder",
                "default_probe",
            ],
            "type_specific_section": "probeable_code_config",
            "supports": {
                "hints": False,  # No traditional hints
                "segmentation": False,  # No comprehension analysis
                "test_cases": True,  # Uses test cases for code submission
            },
        }

    # --- Submission Execution ---

    def submit(
        self,
        submission: "Submission",
        raw_input: str,
        problem: "Problem",
        context: dict[str, Any],
    ) -> SubmissionOutcome:
        """
        Execute Probeable Code submission asynchronously via Celery.

        Code submission requires async because it involves:
        - Docker containers for code execution
        - Test case execution

        IMPORTANT: We pass submission_id to the pipeline so it UPDATES the existing
        submission created by the view, instead of creating a duplicate.
        """
        from purplex.problems_app.tasks.pipeline import execute_probeable_code_pipeline

        # Queue the Celery task with submission_id to prevent duplicates
        task = enqueue(
            execute_probeable_code_pipeline,
            [
                problem.id,
                raw_input,  # The student's code
                context["user_id"],
                context.get("problem_set_id"),
                context.get("course_id"),
                str(submission.submission_id),  # CRITICAL: Pass existing submission ID
            ],
            context["request_id"],
            context,
        )

        logger.info(
            f"Probeable Code submission queued: task_id={task.id}, "
            f"problem={problem.slug}, user={context['user_id']}, "
            f"submission_id={submission.submission_id}"
        )

        return SubmissionOutcome(complete=False, submission=submission, task_id=task.id)
