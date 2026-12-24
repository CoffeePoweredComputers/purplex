"""
Probeable Spec activity handler.

"Ask the Client": like Probeable Code, but the student writes the
specification in natural language and an LLM turns it into code.

Flow:
1. Student sees the statement and the function signature
2. Student probes: enters input, gets output (sync API - reuses ProbeService)
3. Probe limit enforced based on probe_mode; it never stops a submission
4. Student writes a specification of what the client wants
5. LLM generates code from it (reuses EiPL pipeline)
6. Code tested against test cases

The LLM writes ONE version (``variation_count = 1``), shown as the same ordered
test ladder as probeable_code and scored by tests passed.

Grading: Test pass + comprehension level (reuses EiPL logic)
"""

import logging
from typing import TYPE_CHECKING, Any

from ...languages.signature import parse_function_signature
from ...probe_modes import REFILL_SECONDS_DEFAULT, probe_mode_of
from .. import register_handler
from ..authoring import (
    BASICS_WITH_DESCRIPTION,
    COMPLETION_FIELDS,
    LEVELS,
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


@register_handler("probeable_spec")
class ProbeableSpecHandler(ActivityHandler):
    """Handler for Probeable Spec problems.

    Combines probe discovery (from ProbeableCode) with NL explanation
    processing (from EiPL). Uses segmentation for comprehension analysis.
    """

    MIN_INPUT_LENGTH = 10
    MAX_INPUT_LENGTH = 1000

    # One version, graded and shown like probeable_code's student code.
    variation_count = 1

    SUPPORTED_LANGUAGES = ("python", "java", "c")

    AUTHORING = Authoring(
        pane=function_pane(width=480, foot="try_question"),
        tabs=(BASICS_WITH_DESCRIPTION, TESTS, PROBES, LEVELS),
        not_authored={**SYSTEM_FIELDS, **COMPLETION_FIELDS},
    )

    @property
    def type_name(self) -> str:
        return "probeable_spec"

    # --- Input Validation ---

    def validate_input(self, raw_input: str, problem: "Problem") -> ValidationResult:
        """Validate NL description input (same as EiPL)."""
        text = raw_input.strip()

        if len(text) < self.MIN_INPUT_LENGTH:
            return ValidationResult(
                is_valid=False,
                error=f"Description must be at least {self.MIN_INPUT_LENGTH} characters",
            )

        if len(text) > self.MAX_INPUT_LENGTH:
            return ValidationResult(
                is_valid=False,
                error=f"Description must be under {self.MAX_INPUT_LENGTH} characters",
            )

        return ValidationResult(is_valid=True)

    # --- Grading (reuses EiPL logic) ---

    def calculate_grade(self, submission: "Submission") -> str:
        """
        Calculate grade for Probeable Spec submission.

        Grading Dimensions:
        1. Correctness: Must pass all tests
        2. High-levelness: If segmentation enabled, must meet threshold

        Returns: 'complete', 'partial', or 'incomplete'
        """
        # Dimension 1: Correctness
        if not submission.passed_all_tests:
            logger.debug(
                f"Submission {submission.submission_id}: incorrect (failed tests)"
            )
            return "incomplete"

        # Dimension 2: High-levelness (segmentation check)
        if not submission.problem.segmentation_enabled:
            logger.debug(
                f"Submission {submission.submission_id}: complete (segmentation disabled)"
            )
            return "complete"

        # Segmentation must exist when enabled
        if not hasattr(submission, "segmentation"):
            logger.warning(
                f"Submission {submission.submission_id}: incomplete (missing segmentation)"
            )
            return "incomplete"

        segmentation = submission.segmentation

        # Get threshold (DB field is single source of truth)
        threshold = submission.problem.get_segmentation_threshold

        # Apply threshold-based grading
        segment_count = segmentation.segment_count

        if segment_count <= threshold:
            logger.debug(
                f"Submission {submission.submission_id}: complete "
                f"(segments={segment_count} <= threshold={threshold})"
            )
            return "complete"  # Correct + high-level
        else:
            logger.debug(
                f"Submission {submission.submission_id}: partial "
                f"(segments={segment_count} > threshold={threshold})"
            )
            return "partial"  # Correct but low-level

    def is_correct(self, submission: "Submission") -> bool:
        """Check if submission is correct (passes all tests)."""
        return submission.passed_all_tests

    # --- Completion Evaluation ---

    def evaluate_completion(self, submission: "Submission", problem: "Problem") -> str:
        """
        Evaluate completion status for progress tracking.

        For Probeable Spec: Requires correctness + high-level comprehension (if enabled).

        Returns: 'complete', 'partial', or 'incomplete'
        """
        # Perfect test score required
        if submission.score < 100:
            return "incomplete"

        # If segmentation is enabled, must pass segmentation
        if problem.segmentation_enabled:
            if hasattr(submission, "segmentation") and submission.segmentation:
                return "complete" if submission.segmentation.passed else "partial"
            else:
                # No segmentation data when it's required
                return "incomplete"

        # All criteria met
        return "complete"

    # --- Data Extraction (reuses EiPL logic) ---

    def extract_variations(self, submission: "Submission") -> list[str]:
        """Extract code variations from submission."""
        variations = submission.code_variations.all().order_by("variation_index")
        return [v.generated_code for v in variations]

    def extract_test_results(
        self,
        submission: "Submission",
        problem: "Problem",
        *,
        show_hidden: bool = False,
    ) -> list[dict[str, Any]]:
        """Return the generated version's tests as the probeable ladder.

        Same shape and locking as ``probeable_code``: pass counts cover every
        test, rows after the first failure are reported as ``lockedCount``.
        """
        return build_test_ladder(submission, problem, show_hidden=show_hidden)

    def count_variations(self, submission: "Submission") -> int:
        """Count total variations for submission."""
        return submission.code_variations.count()

    def count_passing_variations(self, submission: "Submission") -> int:
        """Count variations that pass all tests."""
        from django.db import models

        return submission.code_variations.filter(
            tests_passed=models.F("tests_total"), tests_total__gt=0
        ).count()

    # --- API Configuration ---

    def get_problem_config(self, problem: "Problem") -> dict[str, Any]:
        """Return configuration for frontend rendering of Probeable Spec problems."""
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
                "code_read_only": True,  # Read-only code display (if any)
                "section_label": "Ask the client, then write the specification",
            },
            "input": {
                "type": "probeable_spec",  # Combined probe + NL input
                "label": "Write the specification",
                "placeholder": "The function should...",
                "min_length": self.MIN_INPUT_LENGTH,
                "max_length": self.MAX_INPUT_LENGTH,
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
                "available": [],  # No traditional hints - probing is the discovery mechanism
                "enabled": False,
            },
            "feedback": {
                "show_variations": True,  # Show LLM-generated code
                "show_segmentation": problem.segmentation_enabled,  # Comprehension analysis
                "show_test_results": True,
                "show_probe_history": True,  # Show past probe queries
            },
        }

    def serialize_result(
        self, submission: "Submission", *, show_hidden: bool = False
    ) -> dict[str, Any]:
        """Serialize like ``probeable_code``, plus the explanation and segmentation.

        ``student_code`` is the one version the LLM wrote from the student's
        explanation; ``explanation`` is what the student wrote.
        """
        result = {
            "student_code": submission.processed_code or "",
            "explanation": submission.raw_input or "",
            "test_results": [],
            "segmentation": None,
        }

        if hasattr(submission, "problem") and submission.problem:
            result["test_results"] = self.extract_test_results(
                submission, submission.problem, show_hidden=show_hidden
            )

        # Serialize segmentation (full data for modal display)
        if hasattr(submission, "segmentation") and submission.segmentation:
            seg = submission.segmentation
            threshold = submission.problem.get_segmentation_threshold

            result["segmentation"] = {
                "segment_count": seg.segment_count,
                "comprehension_level": seg.comprehension_level,
                "passed": seg.passed,
                "threshold": threshold,
                # Full data for SegmentAnalysisModal
                "segments": seg.segments,
                "code_mappings": seg.code_mappings,
                "reference_code": seg.reference_code,
                "feedback_message": seg.feedback_message,
                "confidence_score": seg.confidence_score,
                "suggested_improvements": seg.suggested_improvements,
            }

        return result

    def get_admin_config(self) -> dict[str, Any]:
        """Return admin UI configuration for Probeable Spec problems."""
        return {
            "hidden_sections": ["mcq_options", "image_config", "buggy_code"],
            "required_fields": ["title", "function_signature", "reference_solution"],
            "optional_fields": [
                "description",
                "tags",
                "categories",
                "segmentation_config",
                "probe_mode",
                "max_probes",
                "refill_seconds",
                "cooldown_attempts",
                "cooldown_refill",
                "probe_first_reminder",
                "default_probe",
            ],
            "type_specific_section": "probeable_spec_config",
            "supports": {
                "hints": False,  # No traditional hints - probing is the discovery
                "segmentation": True,  # Uses comprehension analysis
                "test_cases": True,  # Uses test cases for code submission
            },
        }

    # --- Submission Execution ---

    def requires_ai_consent(self) -> bool:
        """The student's description goes through the same LLM call as EiPL."""
        return True

    def score_generated_code(self, test_results: list[dict[str, Any]]) -> int:
        """Share of tests passed, the rule ``probeable_code`` uses."""
        passed = sum(r.get("testsPassed", 0) for r in test_results)
        total = sum(r.get("totalTests", 0) for r in test_results)
        return int(passed / total * 100) if total > 0 else 0

    def submit(
        self,
        submission: "Submission",
        raw_input: str,
        problem: "Problem",
        context: dict[str, Any],
    ) -> SubmissionOutcome:
        """
        Execute Probeable Spec submission asynchronously via Celery.

        Reuses the EiPL pipeline since the NL -> code -> test flow is identical.
        The difference is how the student discovered what to describe (probing).

        IMPORTANT: We pass submission_id to the pipeline so it UPDATES the existing
        submission created by the view, instead of creating a duplicate.
        """
        from purplex.problems_app.tasks.pipeline import execute_eipl_pipeline

        # Queue the Celery task with submission_id to prevent duplicates
        task = enqueue(
            execute_eipl_pipeline,
            [
                problem.id,
                raw_input,  # The student's NL description
                context["user_id"],
                context.get("problem_set_id"),
                context.get("course_id"),
                str(submission.submission_id),  # CRITICAL: Pass existing submission ID
            ],
            context["request_id"],
            context,
        )

        logger.info(
            f"Probeable Spec submission queued: task_id={task.id}, "
            f"problem={problem.slug}, user={context['user_id']}, "
            f"submission_id={submission.submission_id}"
        )

        return SubmissionOutcome(complete=False, submission=submission, task_id=task.id)
