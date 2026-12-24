"""
Repository for CourseProblemSet model data access.
"""

from django.db import transaction
from django.db.models import Max, Q

from purplex.problems_app.models import Course, CourseProblemSet, ProblemSet

from .base_repository import BaseRepository


class CourseProblemSetRepository(BaseRepository):
    """
    Repository for all CourseProblemSet-related database queries.

    This repository handles all data access for course-problem set
    relationships including ordering and versioning.
    """

    model_class = CourseProblemSet

    @classmethod
    def get_by_course_and_problem_set(
        cls, course: Course, problem_set: ProblemSet
    ) -> CourseProblemSet | None:
        """Get a specific course-problem set relationship."""
        return (
            CourseProblemSet.objects.filter(course=course, problem_set=problem_set)
            .select_related("course", "problem_set")
            .first()
        )

    @classmethod
    def get_in_course(
        cls,
        course: Course,
        membership_id: int | None = None,
        problem_set_slug: str | None = None,
    ) -> CourseProblemSet | None:
        """Get a course's row by its id or, without one, by problem set slug."""
        lookup = (
            {"id": membership_id}
            if membership_id
            else {"problem_set__slug": problem_set_slug}
        )
        return CourseProblemSet.objects.filter(course=course, **lookup).first()

    @classmethod
    def get_or_add(
        cls,
        course: Course,
        problem_set: ProblemSet,
        order: int,
        is_required: bool,
    ) -> tuple[CourseProblemSet, bool]:
        """Get the problem set's row in the course, adding it if missing."""
        return CourseProblemSet.objects.get_or_create(
            course=course,
            problem_set=problem_set,
            defaults={
                "order": order,
                "is_required": is_required,
                "problem_set_version": problem_set.version,
            },
        )

    @classmethod
    def get_course_problem_sets_ordered(cls, course: Course) -> list[CourseProblemSet]:
        """Get all problem sets for a course, ordered by their sequence."""
        return list(
            CourseProblemSet.objects.filter(course=course)
            .select_related("problem_set")
            .order_by("order", "added_at", "id")
        )

    @classmethod
    def get_problem_set_courses(cls, problem_set: ProblemSet) -> list[CourseProblemSet]:
        """Get all courses that contain a specific problem set."""
        return list(
            CourseProblemSet.objects.filter(problem_set=problem_set)
            .select_related("course")
            .filter(course__is_active=True, course__is_deleted=False)
            .order_by("course__name")
        )

    @classmethod
    def get_required_problem_sets(cls, course: Course) -> list[CourseProblemSet]:
        """Get all required problem sets for a course."""
        return list(
            CourseProblemSet.objects.filter(course=course, is_required=True)
            .select_related("problem_set")
            .order_by("order", "added_at", "id")
        )

    @classmethod
    def get_optional_problem_sets(cls, course: Course) -> list[CourseProblemSet]:
        """Get all optional problem sets for a course."""
        return list(
            CourseProblemSet.objects.filter(course=course, is_required=False)
            .select_related("problem_set")
            .order_by("order", "added_at", "id")
        )

    @classmethod
    def add_problem_set_to_course(
        cls,
        course: Course,
        problem_set: ProblemSet,
        order: int = 0,
        is_required: bool = True,
        problem_set_version: int = 1,
    ) -> CourseProblemSet:
        """Add a problem set to a course with specific ordering and settings."""
        return CourseProblemSet.objects.create(
            course=course,
            problem_set=problem_set,
            order=order,
            is_required=is_required,
            problem_set_version=problem_set_version,
        )

    @classmethod
    def remove_problem_set_from_course(
        cls, course: Course, problem_set: ProblemSet
    ) -> bool:
        """
        Remove a problem set from a course.

        Returns:
            True if removed, False if not found
        """
        deleted, _ = CourseProblemSet.objects.filter(
            course=course, problem_set=problem_set
        ).delete()
        return deleted > 0

    @classmethod
    def update_problem_set_order(
        cls, course: Course, problem_set: ProblemSet, new_order: int
    ) -> bool:
        """Update the order of a problem set in a course."""
        updated = CourseProblemSet.objects.filter(
            course=course, problem_set=problem_set
        ).update(order=new_order)
        return updated > 0

    @classmethod
    def update_problem_set_requirement(
        cls, course: Course, problem_set: ProblemSet, is_required: bool
    ) -> bool:
        """Update whether a problem set is required in a course."""
        updated = CourseProblemSet.objects.filter(
            course=course, problem_set=problem_set
        ).update(is_required=is_required)
        return updated > 0

    @classmethod
    def course_has_problem_set(cls, course: Course, problem_set: ProblemSet) -> bool:
        """Check if a course contains a specific problem set."""
        return CourseProblemSet.objects.filter(
            course=course, problem_set=problem_set
        ).exists()

    @classmethod
    def get_max_order_in_course(cls, course: Course) -> int:
        """Get the maximum order value for problem sets in a course.

        Returns -1 if no problem sets exist, so get_next_order returns 0.
        """
        result = CourseProblemSet.objects.filter(course=course).aggregate(
            max_order=Max("order")
        )
        # Return -1 when empty so next_order starts at 0
        return result["max_order"] if result["max_order"] is not None else -1

    @classmethod
    def reorder_problem_sets(cls, course: Course, membership_ids: list[int]) -> bool:
        """
        Put a course's problem sets in the given order, numbered from 0.

        Args:
            course: The course to update
            membership_ids: The ids of all the course's CourseProblemSet rows,
                each exactly once, in the new order

        Returns:
            False, with nothing changed, if the ids are not exactly the
            course's rows
        """
        with transaction.atomic():
            rows = {
                row.id: row
                for row in CourseProblemSet.objects.select_for_update().filter(
                    course=course
                )
            }
            if sorted(membership_ids) != sorted(rows):
                return False
            for order, membership_id in enumerate(membership_ids):
                rows[membership_id].order = order
            CourseProblemSet.objects.bulk_update(rows.values(), ["order"])
        return True

    @classmethod
    def get_next_order(cls, course: Course) -> int:
        """Get the next available order value for adding a problem set to a course."""
        return cls.get_max_order_in_course(course) + 1

    @classmethod
    def count_problem_sets_in_course(cls, course: Course) -> int:
        """Count the number of problem sets in a course."""
        return CourseProblemSet.objects.filter(course=course).count()

    @classmethod
    def count_required_problem_sets(cls, course: Course) -> int:
        """Count the number of required problem sets in a course."""
        return CourseProblemSet.objects.filter(course=course, is_required=True).count()

    @classmethod
    def get_course_problem_sets_with_stats(
        cls, course: Course
    ) -> list[CourseProblemSet]:
        """Get course problem sets with related statistics."""
        return list(
            CourseProblemSet.objects.filter(course=course)
            .select_related("problem_set")
            .prefetch_related("problem_set__problems")
            .order_by("order", "added_at", "id")
        )

    @classmethod
    def search_course_problem_sets(
        cls, course: Course, query: str
    ) -> list[CourseProblemSet]:
        """Search problem sets within a course by title or description."""
        return list(
            CourseProblemSet.objects.filter(course=course)
            .select_related("problem_set")
            .filter(
                Q(problem_set__title__icontains=query)
                | Q(problem_set__description__icontains=query)
            )
            .order_by("order", "added_at", "id")
        )

    @classmethod
    def get_max_order(cls, course: Course) -> int:
        """
        Alias for get_max_order_in_course for compatibility.
        Get the maximum order value for problem sets in a course.
        """
        return cls.get_max_order_in_course(course)

    @classmethod
    def delete_by_filter(cls, **filters) -> tuple:
        """
        Delete records matching the given filter criteria.

        Args:
            **filters: Keyword arguments for filtering

        Returns:
            Tuple of (number deleted, dict of deletions by model)
        """
        return CourseProblemSet.objects.filter(**filters).delete()
