"""
Instructor content management views.
Ownership-scoped CRUD operations for problems, problem sets, and courses.
"""

import logging

from django.core.exceptions import ValidationError
from django.db import transaction
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from purplex.users_app.permissions import (
    IsInstructor,
    IsInstructorAndOwner,
    IsPrimaryCourseInstructor,
)
from purplex.utils.error_codes import ErrorCode, error_response

from ..models import (
    DebugFixProblem,
    McqProblem,
    ProbeableCodeProblem,
    ProbeableSpecProblem,
    PromptProblem,
    RefuteProblem,
)
from ..repositories import ProblemRepository
from ..serializers import (
    AdminDebugFixProblemSerializer,
    AdminMcqProblemSerializer,
    AdminProbeableCodeProblemSerializer,
    AdminProbeableSpecProblemSerializer,
    AdminProblemSerializer,
    AdminProblemSetSerializer,
    AdminPromptProblemSerializer,
    AdminRefuteProblemSerializer,
    CourseCreateUpdateSerializer,
    CourseDetailSerializer,
    CourseProblemSetSerializer,
    McqProblemSerializer,
    ProbeableCodeProblemSerializer,
    ProblemPolymorphicListSerializer,
    ProblemSetSerializer,
    RefuteProblemSerializer,
)
from ..services.admin_service import AdminProblemService
from ..services.course_service import CourseService
from ..services.instructor_content_service import InstructorContentService

logger = logging.getLogger(__name__)


# Valid problem types - used for validation
VALID_PROBLEM_TYPES = frozenset(
    ["eipl", "mcq", "probeable_code", "refute", "prompt", "debug_fix", "probeable_spec"]
)


class InvalidProblemTypeError(ValueError):
    """Raised when an invalid problem_type is provided."""

    def __init__(self, problem_type: str):
        self.problem_type = problem_type
        valid_types = ", ".join(sorted(VALID_PROBLEM_TYPES))
        super().__init__(
            f"Invalid problem_type: '{problem_type}'. Valid types are: {valid_types}"
        )


def get_serializer_for_problem(problem, for_write=False):
    """Get the appropriate serializer class for a problem instance.

    For types with student serializers (MCQ, Refute, ProbeableCode):
      - Returns student serializer for read, admin for write
    For types with only admin serializers (Prompt, DebugFix, ProbeableSpec):
      - Returns admin serializer for both read and write

    Raises:
        InvalidProblemTypeError: If problem is not a recognized type
    """
    from ..models import EiplProblem  # Import here to avoid circular imports

    if isinstance(problem, McqProblem):
        return AdminMcqProblemSerializer if for_write else McqProblemSerializer
    elif isinstance(problem, ProbeableCodeProblem):
        return (
            AdminProbeableCodeProblemSerializer
            if for_write
            else ProbeableCodeProblemSerializer
        )
    elif isinstance(problem, RefuteProblem):
        return AdminRefuteProblemSerializer if for_write else RefuteProblemSerializer
    # Types with only admin serializers - use admin for both read and write
    elif isinstance(problem, PromptProblem):
        return AdminPromptProblemSerializer
    elif isinstance(problem, DebugFixProblem):
        return AdminDebugFixProblemSerializer
    elif isinstance(problem, ProbeableSpecProblem):
        return AdminProbeableSpecProblemSerializer
    elif isinstance(problem, EiplProblem):
        return AdminProblemSerializer
    else:
        # Unknown problem type - raise error instead of silent fallback
        raise InvalidProblemTypeError(type(problem).__name__)


def get_serializer_for_problem_type(problem_type, for_write=False):
    """Get the appropriate serializer class for a problem type string.

    For types with student serializers (mcq, refute, probeable_code):
      - Returns student serializer for read, admin for write
    For types with only admin serializers (prompt, debug_fix, probeable_spec):
      - Returns admin serializer for both read and write

    Raises:
        InvalidProblemTypeError: If problem_type is not recognized
    """
    if problem_type == "eipl":
        return AdminProblemSerializer
    elif problem_type == "mcq":
        return AdminMcqProblemSerializer if for_write else McqProblemSerializer
    elif problem_type == "probeable_code":
        return (
            AdminProbeableCodeProblemSerializer
            if for_write
            else ProbeableCodeProblemSerializer
        )
    elif problem_type == "refute":
        return AdminRefuteProblemSerializer if for_write else RefuteProblemSerializer
    # Types with only admin serializers - use admin for both read and write
    elif problem_type == "prompt":
        return AdminPromptProblemSerializer
    elif problem_type == "debug_fix":
        return AdminDebugFixProblemSerializer
    elif problem_type == "probeable_spec":
        return AdminProbeableSpecProblemSerializer
    else:
        # Unknown problem type - raise error instead of silent fallback
        raise InvalidProblemTypeError(problem_type)


class InstructorCourseCreateView(APIView):
    """POST: Create a new course (instructor becomes owner)."""

    permission_classes = [IsInstructor]

    def post(self, request):
        # Security: Strip instructor_id - instructors can only create courses they own
        data = {k: v for k, v in request.data.items() if k != "instructor_id"}
        serializer = CourseCreateUpdateSerializer(data=data)
        if serializer.is_valid():
            course = CourseService.create_course(
                instructor=request.user, **serializer.validated_data
            )
            return Response(
                CourseDetailSerializer(course).data, status=status.HTTP_201_CREATED
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class InstructorProblemListView(APIView):
    """GET: List instructor's problems. POST: Create new problem."""

    permission_classes = [IsInstructor]

    def get(self, request):
        problems = InstructorContentService.get_instructor_problems(request.user)
        data = ProblemPolymorphicListSerializer(problems, many=True).data
        InstructorContentService.add_answer_exposure(problems, data, request.user)
        return Response(data)

    def post(self, request):
        data, problem_set_slugs = AdminProblemService.prepare_problem_data(request.data)
        problem_type = data.get("problem_type", "eipl")

        # Validate problem_type before proceeding
        try:
            SerializerClass = get_serializer_for_problem_type(
                problem_type, for_write=True
            )
        except InvalidProblemTypeError as e:
            return Response(
                {
                    "error": str(e),
                    "details": f"Received problem_type: '{problem_type}'",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = SerializerClass(data=data)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    problem = serializer.save(created_by=request.user)
                    if problem_set_slugs:
                        AdminProblemService.create_problem_with_relations(
                            problem, problem_set_slugs
                        )

                    ResponseSerializerClass = get_serializer_for_problem_type(
                        problem_type, for_write=False
                    )
                    return Response(
                        ResponseSerializerClass(problem).data,
                        status=status.HTTP_201_CREATED,
                    )
            except Exception as e:
                logger.error(f"Failed to create problem: {str(e)}")
                return error_response(
                    "Failed to create problem. Please try again.",
                    ErrorCode.SERVER_ERROR,
                    500,
                )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class InstructorProblemDetailView(APIView):
    """GET/PUT/DELETE: Manage own problems."""

    permission_classes = [IsInstructorAndOwner]

    def get_object(self, request, slug):
        problem = InstructorContentService.get_instructor_problem(request.user, slug)
        if problem:
            self.check_object_permissions(request, problem)
        return problem

    def get(self, request, slug):
        problem = self.get_object(request, slug)
        if not problem:
            return error_response(
                "Problem not found or not owned by you", ErrorCode.NOT_FOUND, 404
            )
        SerializerClass = get_serializer_for_problem(problem, for_write=False)
        return Response(SerializerClass(problem).data)

    def put(self, request, slug):
        problem = self.get_object(request, slug)
        if not problem:
            return error_response(
                "Problem not found or not owned by you", ErrorCode.NOT_FOUND, 404
            )

        data, problem_set_slugs = AdminProblemService.prepare_problem_data(request.data)
        SerializerClass = get_serializer_for_problem(problem, for_write=True)
        serializer = SerializerClass(problem, data=data, partial=True)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    updated = serializer.save()
                    if "problem_sets" in request.data:
                        problem_sets = AdminProblemService.get_problem_sets_by_slugs(
                            problem_set_slugs
                        )
                        AdminProblemService.update_problem_set_relations(
                            updated, problem_sets
                        )
                    ResponseSerializerClass = get_serializer_for_problem(
                        updated, for_write=False
                    )
                    return Response(ResponseSerializerClass(updated).data)
            except Exception as e:
                logger.error(f"Failed to update problem {slug}: {str(e)}")
                return error_response(
                    f"Failed to update problem: {str(e)}",
                    ErrorCode.SERVER_ERROR,
                    500,
                )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, slug):
        problem = self.get_object(request, slug)
        if not problem:
            return error_response(
                "Problem not found or not owned by you", ErrorCode.NOT_FOUND, 404
            )
        result = AdminProblemService.delete_problem(problem)
        if result["success"]:
            return Response(status=status.HTTP_204_NO_CONTENT)
        return error_response(result["error"], ErrorCode.VALIDATION_ERROR, 400)


class InstructorTestProblemView(APIView):
    """POST: Test a problem's reference solution."""

    permission_classes = [IsInstructor]

    def post(self, request):
        # Reuse admin test logic
        from .admin_views import AdminTestProblemView

        return AdminTestProblemView().post(request)


class InstructorCheckClaimView(APIView):
    """POST: Whether an input disproves the claim of an unsaved Refute problem."""

    permission_classes = [IsInstructor]

    def post(self, request):
        # Reuse admin check logic
        from .admin_views import AdminCheckClaimView

        return AdminCheckClaimView().post(request)


class InstructorProblemSetListView(APIView):
    """GET: List instructor's problem sets. POST: Create new."""

    permission_classes = [IsInstructor]

    def get(self, request):
        problem_sets = InstructorContentService.get_instructor_problem_sets(
            request.user
        )
        serializer = ProblemSetSerializer(problem_sets, many=True)
        return Response(serializer.data)

    def post(self, request):
        serializer = ProblemSetSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        # The page sends the chosen problems with the new set. The set and its
        # problems are saved together, so a refused list leaves no empty set.
        problem_slugs = request.data.get("problem_slugs")
        result = {}
        try:
            with transaction.atomic():
                problem_set = serializer.save(created_by=request.user)
                if problem_slugs:
                    result = AdminProblemService.create_problem_set_with_problems(
                        problem_set, problem_slugs
                    )
        except ValidationError as e:
            return Response(
                {"problem_slugs": e.messages}, status=status.HTTP_400_BAD_REQUEST
            )

        response_data = ProblemSetSerializer(problem_set).data
        if problem_slugs:
            response_data["problems_added"] = result.get("problems_added", 0)
            missing = result.get("missing_problems", [])
            if missing:
                response_data["warnings"] = [
                    f"Problems not found: {', '.join(missing)}"
                ]
        return Response(response_data, status=status.HTTP_201_CREATED)


class InstructorProblemSetDetailView(APIView):
    """GET/PUT/DELETE: Manage own problem sets."""

    permission_classes = [IsInstructorAndOwner]

    def get_object(self, request, slug):
        ps = InstructorContentService.get_instructor_problem_set(request.user, slug)
        if ps:
            self.check_object_permissions(request, ps)
        return ps

    def get(self, request, slug):
        ps = self.get_object(request, slug)
        if not ps:
            return error_response(
                "Problem set not found or not owned by you", ErrorCode.NOT_FOUND, 404
            )
        # Use AdminProblemSetSerializer to include problems_detail
        return Response(AdminProblemSetSerializer(ps).data)

    def put(self, request, slug):
        ps = self.get_object(request, slug)
        if not ps:
            return error_response(
                "Problem set not found or not owned by you", ErrorCode.NOT_FOUND, 404
            )
        serializer = ProblemSetSerializer(ps, data=request.data, partial=True)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    ps = serializer.save()

                    # Handle problem_slugs if provided
                    problem_slugs = request.data.get("problem_slugs")
                    if problem_slugs is not None:
                        result = AdminProblemService.update_problem_set_with_problems(
                            ps, problem_slugs
                        )
                        response_data = serializer.data
                        response_data["problems_updated"] = result.get(
                            "problems_updated", 0
                        )
                        missing = result.get("missing_problems", [])
                        if missing:
                            response_data["warnings"] = [
                                f"Problems not found: {', '.join(missing)}"
                            ]
                        return Response(response_data)

                    return Response(serializer.data)
            except Exception as e:
                logger.error(f"Failed to update problem set {slug}: {str(e)}")  # nosec B608
                return error_response(
                    f"Failed to update problem set: {str(e)}",
                    ErrorCode.SERVER_ERROR,
                    500,
                )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, slug):
        ps = self.get_object(request, slug)
        if not ps:
            return error_response(
                "Problem set not found or not owned by you", ErrorCode.NOT_FOUND, 404
            )
        ps.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class InstructorCourseProblemSetManageView(APIView):
    """POST: Add problem set to course. PATCH: Update it. DELETE: Remove it."""

    permission_classes = [IsPrimaryCourseInstructor]
    # The admin view overrides these two.
    include_deleted_courses = False

    def get_viewer(self, request):
        """The instructor whose own problems can be edited; None for admins."""
        return request.user

    def get_course(self, request, course_id):
        course = CourseService.get_course_by_id(
            course_id,
            require_active=False,
            include_deleted=self.include_deleted_courses,
        )
        if course:
            self.check_object_permissions(request, course)
        return course

    def item_response(self, request, course, cps, status_code=status.HTTP_200_OK):
        """The problem set's entry in the list that the course page loads."""
        items = CourseService.get_course_problem_sets_for_editor(
            course, self.get_viewer(request)
        )
        return Response(
            next(item for item in items if item["id"] == cps.id), status=status_code
        )

    def post(self, request, course_id):
        course = self.get_course(request, course_id)
        if not course:
            return error_response("Course not found", ErrorCode.NOT_FOUND, 404)

        ps = ProblemRepository.get_problem_set_by_slug(
            request.data.get("problem_set_slug")
        )
        if not ps:
            return error_response("Problem set not found", ErrorCode.NOT_FOUND, 404)

        cps, created = CourseService.get_or_add_course_problem_set(
            course,
            ps,
            order=request.data.get("order"),
            is_required=request.data.get("is_required", True),
        )
        return self.item_response(
            request,
            course,
            cps,
            status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def delete(self, request, course_id, problem_set_slug=None, membership_id=None):
        course = self.get_course(request, course_id)
        if not course:
            return error_response("Course not found", ErrorCode.NOT_FOUND, 404)

        # Support deletion by membership_id (from URL) or problem_set_slug
        if membership_id:
            deleted = CourseService.remove_course_problem_set(course, membership_id)
        else:
            slug = problem_set_slug or request.data.get("problem_set_slug")
            deleted = CourseService.remove_problem_set_from_course(course, slug)[
                "success"
            ]

        if not deleted:
            return error_response("Problem set not in course", ErrorCode.NOT_FOUND, 404)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def patch(self, request, course_id, problem_set_slug=None, membership_id=None):
        """Update order, is_required, due_date or deadline_type."""
        course = self.get_course(request, course_id)
        if not course:
            return error_response("Course not found", ErrorCode.NOT_FOUND, 404)

        if not membership_id and not problem_set_slug:
            return error_response(
                "membership_id or problem_set_slug required",
                ErrorCode.VALIDATION_ERROR,
                400,
            )
        cps = CourseService.get_course_problem_set(
            course, membership_id, problem_set_slug
        )
        if not cps:
            return error_response("Problem set not in course", ErrorCode.NOT_FOUND, 404)

        serializer = CourseProblemSetSerializer(cps, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return self.item_response(request, course, cps)
