"""Service layer for student-related business logic."""

import logging
from typing import TYPE_CHECKING, Any

from django.http import Http404

from ..repositories import (
    ProblemCategoryRepository,
    ProblemRepository,
    ProblemSetMembershipRepository,
    TestCaseRepository,
)

# Import models only for type hints
if TYPE_CHECKING:
    from django.db.models import QuerySet

    from ..models import Problem, ProblemSet

logger = logging.getLogger(__name__)


class StudentService:
    """Handle all student-related business logic."""

    @staticmethod
    def get_active_problems(user=None) -> list["Problem"]:
        """
        Get all active problems visible to students.

        Args:
            user: Optional user for filtering (future use)

        Returns:
            List of active problems with optimized queries
        """
        return ProblemRepository.get_active_problems()

    @staticmethod
    def get_problem_detail(slug: str) -> "Problem":
        """
        Get detailed problem information for students.

        A student may open a problem only through a problem set they may open
        (get_problem_set_detail: a public one), so a problem in no public set
        is "not found" here too.

        Args:
            slug: Problem slug

        Returns:
            Problem instance

        Raises:
            Http404: If problem not found, not active or in no public set
        """
        problem = ProblemRepository.get_problem_by_slug(slug)
        if not problem or not problem.is_active:
            raise Http404("Problem not found")
        memberships = ProblemSetMembershipRepository.get_problem_memberships(problem)
        if not any(membership.problem_set.is_public for membership in memberships):
            raise Http404("Problem not found")
        return problem

    @staticmethod
    def get_handler_config(
        problem: "Problem", problem_set: "ProblemSet | None" = None
    ) -> dict[str, Any]:
        """
        Get a problem's frontend configuration from its type's handler.

        Args:
            problem: Problem instance
            problem_set: The set the problem is shown in. It decides whether
                the correct answer is shown after a submission; without one,
                it is not.

        Returns:
            The handler's config, or {} when the type is unknown or its
            handler fails
        """
        from ..handlers import get_handler, is_registered
        from ..handlers.result_visibility import correct_answer_revealed

        problem_type = problem.problem_type
        if not is_registered(problem_type):
            return {}
        try:
            config = get_handler(problem_type).get_problem_config(problem)
        except Exception as e:
            logger.warning(f"Failed to get handler config for {problem_type}: {e}")
            return {}
        feedback = config.get("feedback", {})
        if feedback.get("show_correct_answer"):
            feedback["show_correct_answer"] = correct_answer_revealed(problem_set)
        return config

    @staticmethod
    def withhold_hidden_fields(
        problem_data: dict[str, Any], config: dict[str, Any]
    ) -> None:
        """
        Withhold the signature, reference solution and MCQ answer from students.

        Every student-facing problem payload goes through this one gate. A
        field is sent only when the handler config says it is shown, so with
        no config ({}) all are withheld. The correct options of an MCQ are sent
        only with a submission's result, and only when its problem set reveals
        them (handlers.result_visibility.correct_answer_revealed).

        Args:
            problem_data: Problem payload, changed in place
            config: The problem's handler config (get_handler_config)
        """
        display = config.get("display", {})
        feedback = config.get("feedback", {})
        # A hidden signature's types are part of the puzzle.
        if display.get("show_function_signature") is not True:
            problem_data["function_signature"] = None
        # The student UI shows the reference solution as the code to explain
        # or refute, or mapped to the student's words in segment analysis.
        # Otherwise it is the answer (a probeable oracle, a debug-fix fix).
        if (
            display.get("show_reference_code") is not True
            and feedback.get("show_segmentation") is not True
        ):
            problem_data["reference_solution"] = None
        # The stored options flag and explain the correct answer; the input's
        # options are the same ones with only what the student chooses from.
        if "options" in problem_data:
            problem_data["options"] = config.get("input", {}).get("options")

    @staticmethod
    def get_visible_test_cases(problem: "Problem") -> "QuerySet":
        """
        Get only non-hidden test cases for a problem.

        Args:
            problem: Problem instance

        Returns:
            QuerySet of visible test cases
        """
        return TestCaseRepository.get_visible_test_cases(problem)

    @staticmethod
    def get_public_problem_sets() -> "QuerySet":
        """
        Get all public problem sets with optimized queries.

        Returns:
            QuerySet of public problem sets
        """
        # Get all problem sets and filter for public ones
        all_sets = ProblemRepository.get_all_problem_sets()
        # Filter for public sets only
        public_sets = [ps for ps in all_sets if ps.is_public]
        return public_sets

    @staticmethod
    def get_problem_set_detail(slug: str) -> "ProblemSet":
        """
        Get detailed problem set information.

        Args:
            slug: Problem set slug

        Returns:
            ProblemSet instance with related data

        Raises:
            Http404: If problem set not found or not public
        """
        problem_set = ProblemRepository.get_problem_set_with_problems(slug)
        if not problem_set or not problem_set.is_public:
            raise Http404("Problem set not found")
        return problem_set

    @staticmethod
    def get_problem_set_problems(problem_set: "ProblemSet", user=None) -> list[dict]:
        """
        Get ordered problems for a problem set with test cases and handler configs.

        Performance: Uses prefetched data from repository to avoid N+1 queries.
        Test cases, counts, categories, and handler configs are all included.

        The handler configs (display_config, input_config, hints_config, feedback_config)
        come from each problem type's handler via get_problem_config(). This enables
        the frontend to render type-specific UI without hardcoded type checks.

        Args:
            problem_set: ProblemSet instance
            user: Optional user for progress filtering

        Returns:
            List of problem data with ordering, categories, test cases, and handler configs
        """
        # Get problems through the membership table to preserve order
        # Repository returns structured data with categories AND test cases (optimized)
        memberships_data = (
            ProblemSetMembershipRepository.get_problem_set_memberships_with_categories(
                problem_set
            )
        )

        problems_data = []
        for membership in memberships_data:
            problem = membership["problem"]
            problem_obj = membership[
                "problem_obj"
            ]  # Problem model instance for handler calls

            if problem["is_active"]:
                problem_data = {
                    # Core fields (all problem types)
                    "slug": problem["slug"],
                    "title": problem["title"],
                    "description": problem["description"],
                    "difficulty": problem["difficulty"],
                    "problem_type": problem["problem_type"],
                    "programming_language": problem["programming_language"],
                    "order": membership["order"],
                    "categories": problem["categories"],
                    # Test cases (all types)
                    "test_cases": problem["test_cases"],
                    "test_case_count": problem["test_case_count"],
                    "visible_test_case_count": problem["visible_test_case_count"],
                    # SpecProblem fields (EiPL, Prompt) - None for MCQ
                    "function_name": problem["function_name"],
                    "function_signature": problem["function_signature"],
                    "reference_solution": problem["reference_solution"],
                    "segmentation_enabled": problem["segmentation_enabled"],
                    "segmentation_config": problem["segmentation_config"],
                    # MCQ fields - None for EiPL/Prompt
                    "question_text": problem["question_text"],
                    "options": problem["options"],
                    "allow_multiple": problem["allow_multiple"],
                    # Prompt-specific fields (image_url, image_alt_text)
                    "image_url": problem["image_url"],
                    "image_alt_text": problem["image_alt_text"],
                }

                # Enrich with handler-provided configs
                # These configs tell the frontend how to render this problem type
                config = StudentService.get_handler_config(problem_obj, problem_set)
                problem_data["display_config"] = config.get("display", {})
                problem_data["input_config"] = config.get("input", {})
                problem_data["hints_config"] = config.get("hints", {})
                problem_data["feedback_config"] = config.get("feedback", {})
                problem_data["probe_config"] = config.get("probe", {})
                StudentService.withhold_hidden_fields(problem_data, config)

                problems_data.append(problem_data)

        return problems_data

    @staticmethod
    def get_all_categories() -> "QuerySet":
        """
        Get all problem categories ordered by their display order.

        Returns:
            QuerySet of ProblemCategory instances
        """
        return ProblemCategoryRepository.get_all_categories()
