"""
Repository for Course model data access.
"""

from typing import Any

from django.contrib.auth.models import User
from django.db.models import Count, Prefetch, Q

from purplex.problems_app.models import (
    Course,
    CourseEnrollment,
    CourseInstructor,
    CourseProblemSet,
    ProblemSetMembership,
)

from .base_repository import BaseRepository


class CourseRepository(BaseRepository):
    """
    Repository for all Course-related database queries.

    This repository handles all data access for courses,
    enrollments, and course-problem set relationships.
    """

    model_class = Course

    @classmethod
    def get_active_course(cls, course_id: str) -> Course | None:
        """
        Get an active, non-deleted course by course_id (case-insensitive).

        Args:
            course_id: The user-defined course ID (e.g., CS101-FALL2024)

        Returns:
            Course instance or None if not found
        """
        return Course.objects.filter(
            course_id__iexact=course_id, is_active=True
        ).first()

    @classmethod
    def get_course_by_slug(cls, slug: str) -> Course | None:
        """Get a course by slug."""
        return Course.objects.filter(slug=slug).first()

    @classmethod
    def get_course_by_id(cls, course_id: str) -> Course | None:
        """Get a non-deleted course by its course_id field (case-insensitive).

        Returns courses regardless of is_active status, but excludes
        soft-deleted courses (is_deleted=True). Use
        get_course_by_id_including_deleted() when you need deleted courses.
        """
        return Course.objects.filter(course_id__iexact=course_id).first()

    @classmethod
    def get_course_by_id_including_deleted(cls, course_id: str) -> Course | None:
        """Get a course by its course_id field, including soft-deleted courses.

        Uses all_objects to bypass the ActiveCourseManager filter, so
        soft-deleted courses are included. Use this for admin views that
        need to manage deleted courses.

        Args:
            course_id: The user-defined course ID (e.g., CS101-FALL2024)

        Returns:
            Course instance or None if not found
        """
        return Course.all_objects.filter(course_id__iexact=course_id).first()

    @classmethod
    def get_course_by_pk(cls, pk: int) -> Course | None:
        """Get a course by its primary key (integer ID)."""
        return Course.objects.filter(pk=pk).first()

    @classmethod
    def course_exists(cls, course_id: str) -> bool:
        """Check if a course exists by course_id (case-insensitive).

        Uses all_objects so uniqueness checks catch soft-deleted courses too.
        """
        return Course.all_objects.filter(course_id__iexact=course_id).exists()

    @classmethod
    def get_course_problem_set_ids(cls, course: Course) -> list[int]:
        """Get list of problem set IDs for a course."""
        return list(course.problem_sets.values_list("id", flat=True))

    @classmethod
    def get_course_problem_sets(cls, course: Course):
        """Get all CourseProblemSet records for a course, ordered by position."""
        return (
            CourseProblemSet.objects.filter(course=course)
            .select_related("problem_set")
            .order_by("order", "added_at", "id")
        )

    @classmethod
    def get_all_courses_with_stats(cls):
        """Get all courses with statistics for admin view.

        Returns:
            QuerySet of Course objects annotated with:
            - problem_sets_count: number of problem sets
            - enrolled_students_count: active enrollments
        """
        return (
            Course.all_objects.prefetch_related("course_instructors__user")
            .annotate(
                problem_sets_count=Count("problem_sets"),
                enrolled_students_count=Count(
                    "enrollments", filter=Q(enrollments__is_active=True)
                ),
            )
            .order_by("-created_at")
        )

    @classmethod
    def get_active_courses_with_stats(cls):
        """Get only active courses with statistics.

        Returns:
            QuerySet of active Course objects annotated with:
            - problem_sets_count: number of problem sets
            - enrolled_students_count: active enrollments
        """
        return (
            Course.objects.filter(is_active=True)
            .prefetch_related("course_instructors__user")
            .annotate(
                problem_sets_count=Count("problem_sets"),
                enrolled_students_count=Count(
                    "enrollments", filter=Q(enrollments__is_active=True)
                ),
            )
            .order_by("-created_at")
        )

    @classmethod
    def get_instructor_courses_with_stats(
        cls, instructor_id: int
    ) -> list[dict[str, Any]]:
        """Get all courses for an instructor with statistics.

        Uses CourseInstructor table so TAs see their courses too.

        Args:
            instructor_id: ID of the instructor

        Returns:
            List of dicts with course data and statistics
        """
        # Get course IDs where this user is an instructor (any role)
        course_ids = CourseInstructor.objects.filter(user_id=instructor_id).values_list(
            "course_id", flat=True
        )

        courses = (
            Course.objects.filter(id__in=course_ids)
            .prefetch_related("course_instructors")
            .annotate(
                problem_sets_count=Count("problem_sets"),
                enrolled_students_count=Count(
                    "enrollments", filter=Q(enrollments__is_active=True)
                ),
            )
            .order_by("-created_at")
        )

        # Build role lookup for this user
        role_map = dict(
            CourseInstructor.objects.filter(
                user_id=instructor_id, course_id__in=course_ids
            ).values_list("course_id", "role")
        )

        result = []
        for c in courses:
            primaries = [
                ci.user.get_full_name() or ci.user.username
                for ci in c.course_instructors.all()
                if ci.role == "primary"
            ]
            result.append(
                {
                    "id": c.id,
                    "course_id": c.course_id,
                    "name": c.name,
                    "description": c.description,
                    "is_active": c.is_active,
                    "enrollment_open": c.enrollment_open,
                    "problem_sets_count": c.problem_sets_count,
                    "enrolled_students_count": c.enrolled_students_count,
                    "created_at": c.created_at,
                    "my_role": role_map.get(c.id, None),
                    "instructor_name": ", ".join(primaries)
                    if primaries
                    else "Unknown Instructor",
                }
            )
        return result

    @classmethod
    def get_user_enrolled_courses_with_data(cls, user_id: int) -> list[dict[str, Any]]:
        """
        Get all courses a user is enrolled in with full data.

        Args:
            user_id: ID of the user

        Returns:
            List of dicts with course and enrollment data
        """
        enrollments = (
            CourseEnrollment.objects.filter(
                user_id=user_id,
                is_active=True,
                course__is_active=True,
                course__is_deleted=False,
            )
            .select_related("course")
            .prefetch_related(
                Prefetch(
                    "course__courseproblemset_set",
                    queryset=CourseProblemSet.objects.order_by(
                        "order", "added_at", "id"
                    ),
                ),
                "course__courseproblemset_set__problem_set__problems",
                "course__course_instructors__user",
            )
            .order_by("-enrolled_at")
        )

        result = []
        for enrollment in enrollments:
            course = enrollment.course
            course_problem_sets = []

            for cps in course.courseproblemset_set.all():
                ps = cps.problem_set
                course_problem_sets.append(
                    {
                        "problem_set_id": ps.id,
                        "problem_set_slug": ps.slug,
                        "problem_set_title": ps.title,
                        "problem_set_description": ps.description,
                        "order": cps.order,
                        "is_required": cps.is_required,
                        "total_problems": ps.problems.count(),
                        "due_date": cps.due_date.isoformat() if cps.due_date else None,
                        "deadline_type": cps.deadline_type,
                    }
                )

            # Build instructor name from primary instructors
            from .course_instructor_repository import CourseInstructorRepository

            instructor_name = (
                CourseInstructorRepository.get_primary_instructor_names(course)
                or "Unknown Instructor"
            )

            result.append(
                {
                    "course": {
                        "id": course.id,
                        "course_id": course.course_id,
                        "name": course.name,
                        "description": course.description,
                        "instructor_name": instructor_name,
                    },
                    "enrolled_at": enrollment.enrolled_at,
                    "problem_sets": course_problem_sets,
                }
            )

        return result

    @classmethod
    def user_is_enrolled(cls, user: User, course: Course) -> bool:
        """
        Check if a user is enrolled in a specific course.

        Args:
            user: The user to check
            course: The course to check enrollment in

        Returns:
            True if user is enrolled, False otherwise
        """
        return CourseEnrollment.objects.filter(
            user=user, course=course, is_active=True
        ).exists()

    @classmethod
    def get_enrollment(cls, user: User, course: Course) -> CourseEnrollment | None:
        """Get a specific enrollment record."""
        return CourseEnrollment.objects.filter(
            user=user, course=course, is_active=True
        ).first()

    @classmethod
    def get_course_enrollments_with_users(cls, course_id: int) -> list[dict[str, Any]]:
        """Get all active enrollments for a course with user data.

        Args:
            course_id: ID of the course

        Returns:
            List of dicts with enrollment and user data
        """
        enrollments = (
            CourseEnrollment.objects.filter(course_id=course_id, is_active=True)
            .select_related("user")
            .order_by("-enrolled_at")
        )

        return [
            {
                "enrollment_id": e.id,
                "enrolled_at": e.enrolled_at,
                "user": {
                    "id": e.user.id,
                    "username": e.user.username,
                    "email": e.user.email,
                    "first_name": e.user.first_name,
                    "last_name": e.user.last_name,
                    "full_name": e.user.get_full_name(),
                },
            }
            for e in enrollments
        ]

    @classmethod
    def get_enrollment_count(cls, course: Course) -> int:
        """Get the count of active enrollments for a course."""
        return CourseEnrollment.objects.filter(course=course, is_active=True).count()

    @classmethod
    def create_enrollment(
        cls, user: User, course: Course, **kwargs
    ) -> CourseEnrollment:
        """Create a new enrollment."""
        return CourseEnrollment.objects.create(user=user, course=course, **kwargs)

    @classmethod
    def get_or_create_enrollment(
        cls, user: User, course: Course
    ) -> tuple[CourseEnrollment, bool]:
        """Get or create an enrollment without modifying existing records.

        Returns:
            Tuple of (enrollment, created) where created is True if new.
        """
        return CourseEnrollment.objects.get_or_create(
            user=user, course=course, defaults={"is_active": True}
        )

    @classmethod
    def update_or_create_enrollment(
        cls, user: User, course: Course, defaults: dict
    ) -> tuple:
        """Update or create an enrollment."""
        return CourseEnrollment.objects.update_or_create(
            user=user, course=course, defaults=defaults
        )

    @classmethod
    def deactivate_enrollment(cls, user: User, course: Course) -> bool:
        """
        Deactivate a user's enrollment in a course.

        Returns:
            True if enrollment was deactivated, False if not found
        """
        updated = CourseEnrollment.objects.filter(
            user=user, course=course, is_active=True
        ).update(is_active=False)
        return updated > 0

    @classmethod
    def get_course_problem_sets_with_data(cls, course_id: int) -> list[dict[str, Any]]:
        """Get all problem sets for a course with full data.

        Args:
            course_id: ID of the course

        Returns:
            List of dicts with problem set data and metadata
        """
        course_problem_sets = (
            CourseProblemSet.objects.filter(course_id=course_id)
            .select_related("problem_set")
            .prefetch_related(
                Prefetch(
                    "problem_set__problemsetmembership_set",
                    queryset=ProblemSetMembership.objects.select_related(
                        "problem"
                    ).order_by("order", "id"),
                )
            )
            .order_by("order", "added_at", "id")
        )

        return [
            {
                "course_problem_set_id": cps.id,
                "order": cps.order,
                "is_required": cps.is_required,
                "problem_set": {
                    "id": cps.problem_set.id,
                    "slug": cps.problem_set.slug,
                    "title": cps.problem_set.title,
                    "description": cps.problem_set.description,
                    "icon_url": (
                        cps.problem_set.icon.url if cps.problem_set.icon else None
                    ),
                    "problems_count": len(memberships),
                    "is_public": cps.problem_set.is_public,
                    "problems": [
                        {
                            "slug": membership.problem.slug,
                            "title": membership.problem.title,
                            "is_active": membership.problem.is_active,
                            "created_by_id": membership.problem.created_by_id,
                        }
                        for membership in memberships
                    ],
                },
                "due_date": cps.due_date.isoformat() if cps.due_date else None,
                "deadline_type": cps.deadline_type,
            }
            for cps in course_problem_sets
            for memberships in [cps.problem_set.problemsetmembership_set.all()]
        ]

    @classmethod
    def get_course_problem_set(
        cls, course: Course, problem_set_slug: str
    ) -> CourseProblemSet | None:
        """Get a specific course-problem set relationship."""
        return (
            CourseProblemSet.objects.filter(
                course=course, problem_set__slug=problem_set_slug
            )
            .select_related("problem_set")
            .first()
        )

    @classmethod
    def add_problem_set_to_course(
        cls, course: Course, problem_set, order: int = 0
    ) -> CourseProblemSet:
        """Add a problem set to a course."""
        return CourseProblemSet.objects.create(
            course=course, problem_set=problem_set, order=order
        )

    @classmethod
    def remove_problem_set_from_course(cls, course: Course, problem_set) -> bool:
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
        cls, course: Course, problem_set, new_order: int
    ) -> bool:
        """Update the order of a problem set in a course."""
        updated = CourseProblemSet.objects.filter(
            course=course, problem_set=problem_set
        ).update(order=new_order)
        return updated > 0

    @classmethod
    def course_has_problem_set(cls, course: Course, problem_set) -> bool:
        """Check if a course contains a specific problem set."""
        return CourseProblemSet.objects.filter(
            course=course, problem_set=problem_set
        ).exists()

    @classmethod
    def get_courses_containing_problem_set(
        cls, problem_set_id: int
    ) -> list[dict[str, Any]]:
        """Get all courses that contain a specific problem set.

        Args:
            problem_set_id: ID of the problem set

        Returns:
            List of dicts with course data
        """
        from .course_instructor_repository import CourseInstructorRepository

        courses = (
            Course.objects.filter(
                course_problem_sets__problem_set_id=problem_set_id,
                is_active=True,
            )
            .distinct()
            .prefetch_related("course_instructors__user")
        )

        return [
            {
                "id": c.id,
                "course_id": c.course_id,
                "name": c.name,
                "instructor_name": CourseInstructorRepository.get_primary_instructor_names(
                    c
                )
                or "Unknown Instructor",
            }
            for c in courses
        ]

    @classmethod
    def get_unassigned_problem_sets_for_course(
        cls, course_id: str
    ) -> list[dict[str, Any]]:
        """Get problem sets not yet assigned to a course.

        Args:
            course_id: Course identifier

        Returns:
            List of dicts with available problem set data
        """
        from ..models import ProblemSet

        # Get assigned problem set IDs (case-insensitive course_id match)
        assigned_ids = CourseProblemSet.objects.filter(
            course__course_id__iexact=course_id
        ).values_list("problem_set_id", flat=True)

        # Get available problem sets
        problem_sets = (
            ProblemSet.objects.filter(is_public=True)
            .exclude(id__in=assigned_ids)
            .order_by("title")
        )

        return [
            {
                "id": ps.id,
                "slug": ps.slug,
                "title": ps.title,
                "description": ps.description,
                "problems_count": ps.problems.count(),
            }
            for ps in problem_sets
        ]

    @classmethod
    def search_courses(cls, query: str) -> list[dict[str, Any]]:
        """Search for courses by name, description, or course_id.

        Args:
            query: Search query string

        Returns:
            List of dicts with matching course data
        """
        from .course_instructor_repository import CourseInstructorRepository

        courses = Course.objects.filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(course_id__icontains=query),
            is_active=True,
        ).prefetch_related("course_instructors__user")

        return [
            {
                "id": c.id,
                "course_id": c.course_id,
                "name": c.name,
                "description": c.description,
                "instructor_name": CourseInstructorRepository.get_primary_instructor_names(
                    c
                )
                or "Unknown Instructor",
                "enrollment_open": c.enrollment_open,
            }
            for c in courses
        ]

    @classmethod
    def get_all_names(cls) -> list[str]:
        """
        Get all unique course names for filter dropdowns.

        Returns:
            List of course names, sorted alphabetically
        """
        return list(
            Course.objects.values_list("name", flat=True).order_by("name").distinct()
        )
