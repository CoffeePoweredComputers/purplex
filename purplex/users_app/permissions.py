"""
Clean permission system for Purplex.
No debug bypasses, no backdoors - just proper permission checks.
"""

from rest_framework import permissions


class IsAuthenticated(permissions.BasePermission):
    """
    Simple authenticated user check without any debug bypasses.
    """

    def has_permission(self, request, view) -> bool:
        return request.user and request.user.is_authenticated


class IsAdmin(permissions.BasePermission):
    """
    Allow access to admin users only.
    """

    def has_permission(self, request, view) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False

        # Check user profile for admin role
        if hasattr(request.user, "profile"):
            return request.user.profile.role == "admin"

        # Fallback to Django superuser status
        return request.user.is_superuser


class IsInstructor(permissions.BasePermission):
    """
    Allow access to instructor users only.
    """

    def has_permission(self, request, view) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False

        # Check user profile for instructor role
        if hasattr(request.user, "profile"):
            role = request.user.profile.role
            return role in ["instructor", "admin"]

        # Fallback to Django staff status
        return request.user.is_staff or request.user.is_superuser


class IsCourseInstructor(permissions.BasePermission):
    """
    Allow access to any instructor (primary or TA) of a specific course.

    Both primaries and TAs have legitimate educational interest under FERPA,
    so this permission covers viewing students, analytics, and submissions.
    """

    def has_object_permission(self, request, view, obj) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False

        if request.user.is_superuser:
            return True

        # Resolve course from obj
        course = (
            obj if hasattr(obj, "course_instructors") else getattr(obj, "course", None)
        )
        if course and hasattr(course, "is_instructor"):
            return course.is_instructor(request.user)

        return False


class IsPrimaryCourseInstructor(permissions.BasePermission):
    """
    Allow access only to primary instructors of a course.

    Gates destructive operations: course deletion, membership management,
    and team management.
    """

    def has_object_permission(self, request, view, obj) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False

        if request.user.is_superuser:
            return True

        course = (
            obj if hasattr(obj, "course_instructors") else getattr(obj, "course", None)
        )
        if course and hasattr(course, "is_primary_instructor"):
            return course.is_primary_instructor(request.user)

        return False


class IsInstructorAndOwner(permissions.BasePermission):
    """
    Combined permission: Must be instructor AND own the resource.
    Checks created_by field for problems/problem sets, instructor field for courses.
    Admins bypass ownership checks.
    """

    def has_permission(self, request, view) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False
        if hasattr(request.user, "profile"):
            return request.user.profile.role in ["instructor", "admin"]
        return request.user.is_staff or request.user.is_superuser

    def has_object_permission(self, request, view, obj) -> bool:
        # Admins get full access
        if hasattr(request.user, "profile") and request.user.profile.role == "admin":
            return True
        if request.user.is_superuser:
            return True

        # Instructors only access their own resources
        if hasattr(obj, "created_by"):
            return obj.created_by_id == request.user.id
        if hasattr(obj, "is_instructor"):
            # Multi-instructor: any role counts as ownership
            return obj.is_instructor(request.user)

        return False
