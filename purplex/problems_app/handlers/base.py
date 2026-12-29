"""
Base handler for activity types.

This module defines the abstract base class for all activity type handlers.
Each activity type (EiPL, Direct Code, Multiple Choice, etc.) implements
this interface to handle its specific logic.
"""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..languages import DEFAULT_LANGUAGE, language_for

if TYPE_CHECKING:
    from purplex.problems_app.languages import Language
    from purplex.problems_app.models import Problem
    from purplex.submissions.models import Submission


def enqueue(task: Any, args: list[Any], task_id: str, context: dict[str, Any]) -> Any:
    """Queue a submission pipeline task; every async handler goes through here.

    ``context["celery_queue"]``, when set, names the Celery queue to send the
    task to (the demo queue for demo visitors). Without it the task goes to
    the default queue exactly as a plain ``apply_async`` would: no ``queue``
    option is passed at all.

    Args:
        task: The Celery task (e.g. ``execute_eipl_pipeline``).
        args: Positional arguments for the task.
        task_id: The task id; the views pass the request id so SSE can track it.
        context: The handler's submission context.

    Returns:
        The ``AsyncResult`` from ``apply_async``.
    """
    options: dict[str, Any] = {}
    queue = context.get("celery_queue")
    if queue:
        options["queue"] = queue
    return task.apply_async(args=args, task_id=task_id, **options)


@dataclass
class ValidationResult:
    """Result of input validation."""

    is_valid: bool
    error: str | None = None


@dataclass
class ProcessingResult:
    """Result of submission processing."""

    success: bool
    processed_code: str | None = None
    error: str | None = None
    type_specific_data: dict[str, Any] | None = None


@dataclass
class SubmissionOutcome:
    """
    Result of handler.submit() - encapsulates sync vs async execution.

    For synchronous handlers (e.g., MCQ):
        - complete=True
        - submission contains the finalized result

    For asynchronous handlers (e.g., EiPL):
        - complete=False
        - task_id contains the Celery task ID for polling
    """

    complete: bool
    submission: "Submission"
    task_id: str | None = None
    error: str | None = None
    result_data: dict[str, Any] = field(default_factory=dict)


class ActivityHandler(ABC):
    """
    Base class for activity type handlers.

    Each activity type (EiPL, Direct Code, Multiple Choice, etc.)
    implements this interface to handle its specific logic.
    """

    # Programming language keys (see ``languages.LANGUAGES``) this type supports.
    SUPPORTED_LANGUAGES: tuple[str, ...] = ("python",)

    @property
    @abstractmethod
    def type_name(self) -> str:
        """Unique identifier for this activity type."""
        pass

    # ─── Input Validation ───────────────────────────────────────

    @abstractmethod
    def validate_input(self, raw_input: str, problem: "Problem") -> ValidationResult:
        """
        Validate user input before submission processing.
        Called before creating the Submission object.
        """
        pass

    # ─── Submission Processing ──────────────────────────────────

    def process_submission(
        self, submission: "Submission", raw_input: str, problem: "Problem"
    ) -> ProcessingResult:
        """
        Process the submission. This is the main type-specific logic.

        Synchronous handlers (MCQ, Refute) override this to process inline.
        Asynchronous handlers (EiPL, Prompt, DebugFix, ProbeableCode,
        ProbeableSpec) inherit this default — their submit() queues a Celery
        pipeline task instead.
        """
        raise NotImplementedError(
            f"{self.type_name} handler does not support direct process_submission(). "
            f"Async handlers delegate processing to Celery pipeline tasks via submit()."
        )

    # ─── Grading ────────────────────────────────────────────────

    @abstractmethod
    def calculate_grade(self, submission: "Submission") -> str:
        """
        Calculate grade based on submission results.

        Returns: 'complete', 'partial', or 'incomplete'
        """
        pass

    @abstractmethod
    def is_correct(self, submission: "Submission") -> bool:
        """
        Determine if submission meets correctness criteria.

        For EiPL: All tests pass
        For Direct Code: All tests pass
        For MCQ: Correct answer selected
        """
        pass

    # ─── Completion Evaluation ──────────────────────────────────

    @abstractmethod
    def evaluate_completion(self, submission: "Submission", problem: "Problem") -> str:
        """
        Evaluate completion status for progress tracking.

        For EiPL: Requires correctness + high-level comprehension
        For Direct Code: Just correctness
        For MCQ: Just correctness

        Returns: 'complete', 'partial', or 'incomplete'
        """
        pass

    # ─── Data Extraction ────────────────────────────────────────

    @abstractmethod
    def extract_variations(self, submission: "Submission") -> list[str]:
        """
        Extract code variations from a submission.

        For EiPL: Returns all generated code variations
        For Direct Code: Returns the single submitted code
        """
        pass

    @abstractmethod
    def extract_test_results(
        self,
        submission: "Submission",
        problem: "Problem",
        *,
        show_hidden: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Extract test results in frontend-compatible format.

        ``show_hidden`` is for staff only (``CourseService.sees_hidden_tests``).
        By default hidden tests are counts, never rows (``student_tests``).
        """
        pass

    @abstractmethod
    def count_variations(self, submission: "Submission") -> int:
        """
        Count total variations for a submission.
        """
        pass

    @abstractmethod
    def count_passing_variations(self, submission: "Submission") -> int:
        """
        Count variations that pass all tests.
        """
        pass

    # ─── API Configuration ──────────────────────────────────────

    @abstractmethod
    def get_problem_config(self, problem: "Problem") -> dict[str, Any]:
        """
        Return configuration for frontend rendering.

        Returns dict with:
        - display: How to show the problem
        - input: What input component to use
        - hints: Available hint types
        - feedback: What feedback to show
        """
        pass

    def arrange_for_student(
        self, config: dict[str, Any], problem: "Problem", user_id: int | None
    ) -> None:
        """
        Change ``get_problem_config``'s result in place for one student.

        Default: nothing. MCQ orders its shuffled options here.
        """
        return None

    @abstractmethod
    def serialize_result(
        self, submission: "Submission", *, show_hidden: bool = False
    ) -> dict[str, Any]:
        """
        Serialize submission result for API response.

        Returns type-specific data for the feedback panel. ``show_hidden`` as
        in ``extract_test_results``.
        """
        pass

    def rebuild_result_fields(
        self, submission: "Submission", *, may_run: bool = True
    ) -> dict[str, Any] | None:
        """
        Rebuild what the submit response said beside ``result``.

        For showing the student a graded submission again. Types whose result
        is all in ``serialize_result`` have nothing to add (``{}``). None
        means the outcome cannot be rebuilt right now. With ``may_run``
        false the problem's code must not be run for it.
        """
        return {}

    @abstractmethod
    def get_admin_config(self) -> dict[str, Any]:
        """
        Return configuration for admin UI rendering.

        Returns dict with:
        - hidden_sections: List of section names to hide (e.g., ['code_solution', 'test_cases'])
        - required_fields: List of required field names
        - optional_fields: List of optional field names
        - type_specific_section: Component name for type-specific input (or None)
        - supports: Dict of feature flags (hints, segmentation, test_cases, etc.)
        """
        pass

    # ─── Submission Execution ────────────────────────────────────

    @abstractmethod
    def submit(
        self,
        submission: "Submission",
        raw_input: str,
        problem: "Problem",
        context: dict[str, Any],
    ) -> "SubmissionOutcome":
        """
        Execute the full submission lifecycle for this activity type.

        This method owns the execution model (sync vs async) for the type.
        - Synchronous handlers (MCQ): process inline, return complete=True
        - Asynchronous handlers (EiPL): queue Celery task, return complete=False

        Args:
            submission: The Submission record (already created, status='pending')
            raw_input: The user's input
            problem: The Problem being submitted to
            context: Additional context (user_id, problem_set_id, course_id, etc.)

        Returns:
            SubmissionOutcome with either complete results or task_id for polling
        """
        pass

    # ─── Policy Declarations ────────────────────────────────────

    def requires_ai_consent(self) -> bool:
        """
        Whether this activity type sends user input through AI processing.

        Handlers that invoke LLM calls (EiPL, Prompt, etc.) should override
        to return True. The submission view gates on this before creating a
        Submission row so denial produces a structured 403 without orphan data.
        """
        return False

    # ─── Generated-Code Policy (types run by execute_eipl_pipeline) ──

    #: How many code versions the LLM writes from the student's description.
    variation_count: int = 5

    def score_generated_code(self, test_results: list[dict[str, Any]]) -> int:
        """
        Score the LLM-generated versions of a description, 0-100.

        Default: the share of versions that pass every test. Handlers whose
        single version is graded like student code override this.

        Args:
            test_results: One dict per version with ``success``,
                ``testsPassed`` and ``totalTests``.
        """
        if not test_results:
            return 0
        passing = sum(1 for r in test_results if r.get("success", False))
        return int(passing / len(test_results) * 100)

    # ─── Optional Hooks ─────────────────────────────────────────

    def on_submission_created(self, submission: "Submission") -> None:
        """Hook called after submission is created but before processing."""
        pass

    def on_submission_complete(self, submission: "Submission") -> None:
        """Hook called after submission processing is complete."""
        pass

    # ─── Shared Utilities ─────────────────────────────────────────

    @staticmethod
    def _display_language(problem: "Problem") -> "Language | None":
        """The language for ``_format_function_call``; None for Python.

        None keeps the original Python call format byte for byte.
        """
        language = language_for(problem)
        return None if language.key == DEFAULT_LANGUAGE else language

    @staticmethod
    def _format_function_call(
        function_name: str,
        input_values: list[Any] | Any,
        language: "Language | None" = None,
    ) -> str:
        """
        Format a function call string from function name and input values.

        Args:
            function_name: Name of the function
            input_values: Either a list of arguments or a single argument
            language: The problem's programming language. Values are written
                with its ``format_value`` (Java: ``f(true, {1, 2})``). None
                keeps the Python format below.

        Returns:
            Formatted function call string, e.g., "my_func(1, 'hello', [1, 2])"
        """
        if language is not None:
            values = input_values if isinstance(input_values, list) else [input_values]
            args = ", ".join(language.format_value(v) for v in values)
            return f"{function_name}({args})"
        if isinstance(input_values, list):
            # Use json.dumps for strings to ensure proper quoting, repr for others
            args = ", ".join(
                json.dumps(v) if isinstance(v, str) else repr(v) for v in input_values
            )
        else:
            # Single value case
            args = (
                json.dumps(input_values)
                if isinstance(input_values, str)
                else repr(input_values)
            )
        return f"{function_name}({args})"
