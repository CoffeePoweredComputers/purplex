"""
Service layer for instructor content management.
Handles ownership-scoped CRUD operations for problems, problem sets, and courses.
"""

from django.contrib.auth.models import User

from ..models import Problem, ProblemSet
from ..repositories import (
    ProblemRepository,
    ProblemSetMembershipRepository,
    ProblemSetRepository,
)
from .admin_service import AdminProblemService


class InstructorContentService:
    """Handle instructor-specific content management operations."""

    # === PROBLEMS ===

    @staticmethod
    def get_instructor_problems(user: User) -> list:
        """Get all problems created by this instructor."""
        return ProblemRepository.get_by_creator(user.id)

    @staticmethod
    def get_instructor_problem(user: User, slug: str) -> Problem | None:
        """Get a problem only if owned by instructor."""
        problem = ProblemRepository.get_problem_by_slug(slug)
        if problem and problem.created_by_id == user.id:
            return problem
        return None

    @staticmethod
    def create_problem(user: User, data: dict) -> Problem:
        """Create a problem with user as creator."""
        data["created_by"] = user
        return AdminProblemService.create_problem(data)

    @staticmethod
    def add_answer_exposure(
        problems: list[Problem], items: list[dict], viewer: User | None
    ) -> None:
        """
        Say in which public sets students can see each MCQ's correct answer.

        The problem-set editor warns with it when a set withholds the answer
        of an MCQ that another set reveals. Every MCQ item gets
        ``answer_shown_in``: a list of ``{"slug", "title"}``, both None for a
        set the viewer does not own.

        Args:
            problems: The listed problems
            items: Their serialized form, in the same order; changed in place
            viewer: The instructor to name sets for; None names every set
                (admins)
        """
        mcqs = {
            problem.id: item
            for problem, item in zip(problems, items, strict=True)
            if problem.problem_type == "mcq"
        }
        for item in mcqs.values():
            item["answer_shown_in"] = []
        for (
            membership
        ) in ProblemSetMembershipRepository.get_answer_revealing_memberships(
            list(mcqs)
        ):
            problem_set = membership.problem_set
            named = viewer is None or problem_set.created_by_id == viewer.id
            mcqs[membership.problem_id]["answer_shown_in"].append(
                {
                    "slug": problem_set.slug if named else None,
                    "title": problem_set.title if named else None,
                }
            )

    # === PROBLEM SETS ===

    @staticmethod
    def get_instructor_problem_sets(user: User) -> list:
        """Get all problem sets created by this instructor."""
        return ProblemSetRepository.get_by_creator(user.id)

    @staticmethod
    def get_instructor_problem_set(user: User, slug: str) -> ProblemSet | None:
        """Get a problem set only if owned by instructor."""
        ps = ProblemSetRepository.get_by_slug(slug)
        if ps and ps.created_by_id == user.id:
            return ps
        return None

    # === COURSES ===
