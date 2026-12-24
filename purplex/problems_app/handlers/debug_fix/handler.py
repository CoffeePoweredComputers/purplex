"""
Debug Fix activity type handler.

Students receive buggy code and must fix it to pass all test cases.
No LLM involved - student directly edits and submits code.
"""

import logging
from typing import TYPE_CHECKING, Any

from ...languages import language_for
from .. import register_handler
from ..authoring import (
    BASICS,
    COMPLETION_FIELDS,
    SYSTEM_FIELDS,
    TESTS,
    Authoring,
    Tab,
    function_pane,
)
from ..base import (
    ActivityHandler,
    SubmissionOutcome,
    ValidationResult,
    enqueue,
)
from ..student_tests import build_version_result

if TYPE_CHECKING:
    from purplex.problems_app.models import Problem
    from purplex.submissions.models import Submission

logger = logging.getLogger(__name__)


@register_handler("debug_fix")
class DebugFixHandler(ActivityHandler):
    """Handler for Debug Fix problems."""

    # buggy_code and reference_solution are in the problem's language; the
    # host-side syntax pre-check is the language's own (none for Java).
    SUPPORTED_LANGUAGES = ("python", "java", "c")

    AUTHORING = Authoring(
        pane=function_pane(width=560),
        tabs=(
            BASICS,
            TESTS,
            Tab(
                "bug",
                needs=("reference", "tests"),
                fields=("buggy_code", "bug_hints"),
                required=("buggy_code",),
            ),
        ),
        checks=("tests_catch_bug",),
        not_authored={**SYSTEM_FIELDS, **COMPLETION_FIELDS},
    )

    MIN_CODE_LENGTH = 10
    MAX_CODE_LENGTH = 10000

    @property
    def type_name(self) -> str:
        return "debug_fix"

    # --- Input Validation ---

    def validate_input(self, raw_input: str, problem: "Problem") -> ValidationResult:
        """Validate fixed code input."""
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
        Calculate grade for Debug Fix submission.

        Simple binary grading: all tests pass = complete, otherwise incomplete.
        """
        if submission.passed_all_tests:
            return "complete"
        return "incomplete"

    def is_correct(self, submission: "Submission") -> bool:
        """Check if Debug Fix submission is correct (passes all tests)."""
        return submission.passed_all_tests

    # --- Completion Evaluation ---

    def evaluate_completion(self, submission: "Submission", problem: "Problem") -> str:
        """
        Evaluate completion status for progress tracking.

        For Debug Fix: Just correctness (no comprehension check).
        """
        if submission.passed_all_tests:
            return "complete"
        return "incomplete"

    # --- Data Extraction ---

    def extract_variations(self, submission: "Submission") -> list[str]:
        """
        Extract code from Debug Fix submission.

        Debug Fix has only one "variation" - the student's fixed code.
        """
        # For debug_fix, we store the fixed code in processed_code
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
        """The tests of the student's fixed code (see ``build_version_result``)."""
        if (
            not hasattr(submission, "code_variations")
            or not submission.code_variations.exists()
        ):
            return []
        return [
            build_version_result(
                submission.code_variations.first(), problem, show_hidden=show_hidden
            )
        ]

    def count_variations(self, submission: "Submission") -> int:
        """Count total variations for Debug Fix submission (always 1)."""
        return 1 if submission.processed_code else 0

    def count_passing_variations(self, submission: "Submission") -> int:
        """Count variations that pass all tests (0 or 1 for Debug Fix)."""
        return 1 if submission.passed_all_tests else 0

    # --- API Configuration ---

    def get_problem_config(self, problem: "Problem") -> dict[str, Any]:
        """Return configuration for frontend rendering of Debug Fix problems."""
        return {
            "display": {
                "show_reference_code": False,  # Don't show solution
                "show_buggy_code": True,  # Show buggy code to edit
                "code_read_only": False,  # Code is editable
                "show_function_signature": True,
                "section_label": "Fix the buggy code",
            },
            "input": {
                "type": "code",
                "language": language_for(problem).key,
                "label": "Fix the code below",
                "initial_code": getattr(problem, "buggy_code", ""),
                "min_length": self.MIN_CODE_LENGTH,
                "max_length": self.MAX_CODE_LENGTH,
            },
            "hints": {
                "available": ["bug_hint"],  # Progressive bug hints
                "bug_hints": getattr(problem, "bug_hints", []),
                "enabled": True,
            },
            "feedback": {
                "show_variations": False,  # No LLM variations
                "show_segmentation": False,  # No comprehension analysis
                "show_test_results": True,
            },
        }

    def serialize_result(
        self, submission: "Submission", *, show_hidden: bool = False
    ) -> dict[str, Any]:
        """Serialize Debug Fix submission result for API response.

        ``variations`` carries the student's code as the single variation, in
        the EiPL shape the frontend reads (``variations[0].code``) to show the
        read-only "Your Submission" editor.
        """
        # The language tells the client how to write the values it shows.
        result = {
            "fixed_code": submission.processed_code or "",
            "programming_language": submission.programming_language,
            "variations": [
                {"code": code} for code in self.extract_variations(submission)
            ],
            "test_results": [],
        }

        # Serialize test results using extract_test_results
        if hasattr(submission, "problem") and submission.problem:
            result["test_results"] = self.extract_test_results(
                submission, submission.problem, show_hidden=show_hidden
            )

        return result

    def get_admin_config(self) -> dict[str, Any]:
        """Return admin UI configuration for Debug Fix problems."""
        return {
            "hidden_sections": ["mcq_options", "image_config"],
            "required_fields": [
                "title",
                "function_signature",
                "reference_solution",
                "buggy_code",
            ],
            "optional_fields": [
                "description",
                "tags",
                "categories",
                "bug_hints",
            ],
            "type_specific_section": "debug_fix_config",
            "supports": {
                "hints": True,  # Bug hints
                "segmentation": False,  # No comprehension analysis
                "test_cases": True,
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
        Execute Debug Fix submission asynchronously via Celery.

        Debug Fix requires async because it involves:
        - Docker containers for code execution
        - Test case execution

        IMPORTANT: We pass submission_id to the pipeline so it UPDATES the existing
        submission created by the view, instead of creating a duplicate.
        """
        from purplex.problems_app.tasks.pipeline import execute_debug_fix_pipeline

        # Queue the Celery task with submission_id to prevent duplicates
        task = enqueue(
            execute_debug_fix_pipeline,
            [
                problem.id,
                raw_input,  # The fixed code
                context["user_id"],
                context.get("problem_set_id"),
                context.get("course_id"),
                str(submission.submission_id),  # CRITICAL: Pass existing submission ID
            ],
            context["request_id"],
            context,
        )

        logger.info(
            f"Debug Fix submission queued: task_id={task.id}, "
            f"problem={problem.slug}, user={context['user_id']}, "
            f"submission_id={submission.submission_id}"
        )

        return SubmissionOutcome(complete=False, submission=submission, task_id=task.id)
