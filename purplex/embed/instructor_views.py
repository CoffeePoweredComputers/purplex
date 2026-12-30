"""What instructors call to get a problem's address for their course site.

Routes are with the other instructor routes, in ``problems_app/urls.py``.
"""

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from purplex.problems_app.services.instructor_content_service import (
    InstructorContentService,
)
from purplex.users_app.permissions import IsInstructor, IsInstructorAndOwner
from purplex.utils.error_codes import ErrorCode, error_response

from .services import lti_embed_service
from .services.demo_limits import EmbedRefusal


class InstructorCourseSitesView(APIView):
    """GET /api/instructor/lti-registrations/: ``[{"id", "name"}]``, the course
    sites an address can be made for. Empty while LTI is not available, and
    the problem-set page then offers no address."""

    permission_classes = [IsInstructor]

    def get(self, request):
        return Response(
            [
                {"id": site.id, "name": site.name}
                for site in lti_embed_service.course_sites()
            ]
        )


class InstructorLtiEmbedView(APIView):
    """POST /api/instructor/problem-sets/<slug>/problems/<problem_slug>/lti-embed/
    {"registration"?}: ``{"address"}``, what to paste into the assignment.

    For the owner of the problem set. ``registration`` is needed only when
    there are several course sites. 201 when the embed was created, 200 when
    it was there; 404 while LTI is not available or when the problem is not in
    the set; 409 ``embed_inactive`` when an administrator switched it off,
    ``problem_inactive`` when the problem itself is inactive.
    """

    permission_classes = [IsInstructorAndOwner]

    def post(self, request, slug, problem_slug):
        problem_set = InstructorContentService.get_instructor_problem_set(
            request.user, slug
        )
        if problem_set is None:
            return error_response(
                "Problem set not found or not owned by you", ErrorCode.NOT_FOUND, 404
            )
        self.check_object_permissions(request, problem_set)
        data = request.data if isinstance(request.data, dict) else {}
        try:
            address, created = lti_embed_service.get_or_create_address(
                request.user, problem_set, problem_slug, data.get("registration")
            )
        except EmbedRefusal as refusal:
            return error_response(refusal.message, refusal.code, refusal.status)
        return Response(
            {"address": address},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
