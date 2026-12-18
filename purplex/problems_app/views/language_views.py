"""Programming language metadata endpoint."""

from rest_framework.response import Response
from rest_framework.views import APIView

from purplex.users_app.permissions import IsAuthenticated

from ..services.language_service import LanguageService


class ProgrammingLanguagesView(APIView):
    """List programming languages and which problem types support each.

    Read-only; the client uses it for editor modes, comment prefixes,
    signature type options and per-language feature flags.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(LanguageService.get_language_metadata())
