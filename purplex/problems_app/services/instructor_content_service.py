"""
Service layer for instructor content management.
Handles ownership-scoped CRUD operations for problems, problem sets, and courses.
"""

from django.contrib.auth.models import User

from ..models import Problem, ProblemSet
from ..repositories import ProblemRepository, ProblemSetRepository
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
