"""The page an outside site frames: /embed/<public_id>/.

Every other Purplex response forbids framing (X-Frame-Options DENY from
Django, SAMEORIGIN from nginx). This one is meant to be framed by any HTTPS
site (any HTTP site too for a SPLICE embed), so it drops X-Frame-Options and
states who may frame it with the Content-Security-Policy frame-ancestors
directive instead. nginx serves it
from its own ``location /embed/`` without the server-level X-Frame-Options
(nginx/sites-available/app.conf).

The body is the Vite embed entry (purplex/client/embed.html): the built
page from dist/ in production, the source page in development, which the
Vite dev server proxies /embed/ to (its module script is then served by
Vite).

Also here: the visitor-session endpoint (POST /api/embed/session/), the
in-embed consent endpoint (POST /api/embed/consent/) and the embed's problem
(GET /api/embed/problem/).
"""

import logging
from pathlib import Path

from csp.constants import HEADER
from csp.utils import build_policy
from django.conf import settings
from django.http import Http404, HttpResponse
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_safe
from rest_framework import status
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from purplex.users_app.models import ConsentMethod, ConsentType
from purplex.users_app.permissions import IsAuthenticated
from purplex.users_app.services.consent_service import ConsentService
from purplex.users_app.utils.request_helpers import get_client_ip
from purplex.utils.error_codes import ErrorCode, error_response

from .models import EmbedMode
from .repositories import EmbedRepository
from .services import session_service
from .services.demo_limits import EmbedRefusal

logger = logging.getLogger(__name__)

# The session request is {"public_id": "<22 characters>", "language": "es"};
# anything much larger is not a real request.
SESSION_MAX_BODY_BYTES = 1024

# Local origins the cross-site test harness frames the embed from. Only
# allowed when DEBUG is on.
DEBUG_FRAME_ANCESTORS = ("http://localhost:*", "http://127.0.0.1:*")

CLIENT_DIR = Path(settings.BASE_DIR) / "purplex" / "client"
# The page Vite builds from embed.html (production).
BUILT_PAGE = CLIENT_DIR / "dist" / "embed.html"
# The source page, for the Vite dev server (development).
SOURCE_PAGE = CLIENT_DIR / "embed.html"


def read_page() -> str | None:
    """The embed page's HTML, or None when it has not been built."""
    path = SOURCE_PAGE if settings.DEBUG else BUILT_PAGE
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        logger.error("Embed page missing: %s (run yarn build)", path)
        return None


def embed_frame_ancestors(mode: str = EmbedMode.DEMO) -> list[str]:
    """Origins allowed to frame an embed of ``mode``.

    A demo embed: any HTTPS site. A SPLICE embed: any HTTP or HTTPS site,
    because SPLICE consumers include textbooks previewed over plain HTTP and
    the SPLICE catalog's own validator, which frames the page from an
    ``http://`` page (CSSPLICE/splice-catalog, src/public/iframeValidator.html);
    with ``https:`` alone it never receives a message and the check fails.
    The page holds no secret a framing page could read either way.
    """
    sources = ["https:"]
    if mode == EmbedMode.SPLICE:
        sources.append("http:")
    elif settings.DEBUG:
        sources.extend(DEBUG_FRAME_ANCESTORS)
    return sources


def embed_content_security_policy(mode: str = EmbedMode.DEMO) -> str:
    """The site's policy (if any) with frame-ancestors set for embeds.

    CSPMiddleware does not overwrite a header the view already set, so the
    rest of the site keeps the configured policy unchanged.
    """
    policy = getattr(settings, "CONTENT_SECURITY_POLICY", None) or {}
    directives = dict(policy.get("DIRECTIVES", {}))
    directives["frame-ancestors"] = embed_frame_ancestors(mode)
    return build_policy(config=directives)


# GET and HEAD: the SPLICE catalog checks that an entry's address is reachable
# with a HEAD request (CSSPLICE/splice-catalog, src/db/validators.ts).
@require_safe
@xframe_options_exempt
def embed_page(request, public_id: str) -> HttpResponse:
    """Serve the embed page: 404 while DEMO_EMBED_ENABLED is off or when no
    active embed has this id."""
    if not settings.DEMO_EMBED_ENABLED:
        raise Http404("Not found")
    embed = EmbedRepository.get_active_by_public_id(public_id)
    if embed is None:
        raise Http404("Not found")
    html = read_page()
    if html is None:
        response = HttpResponse(
            "Embed page not built", content_type="text/plain", status=503
        )
    else:
        response = HttpResponse(html, content_type="text/html")
    response[HEADER] = embed_content_security_policy(embed.mode)
    return response


def _refusal_response(refusal: EmbedRefusal) -> Response:
    return Response(
        {"error": refusal.message, "code": refusal.code, **refusal.extra},
        status=refusal.status,
    )


class EmbedSessionView(APIView):
    """POST /api/embed/session/ {"public_id": ..., "language": ...}: start a
    demo visit.

    Unauthenticated and CSRF-exempt (an APIView without SessionAuthentication
    never enforces CSRF): it creates a throwaway demo user and returns a
    signed token for ``Authorization: Embed <token>``. No Django session is
    created. POST only; bodies over SESSION_MAX_BODY_BYTES are refused before
    they are read.

    ``language`` (optional, default "en") is the visitor's language for AI
    feedback, one of session_service.EMBED_LANGUAGES; any other value is a
    400.

    404 while DEMO_EMBED_ENABLED is off or the embed is unknown or inactive;
    503 while the demo queue is backed up or Redis is down; 429 past the
    per-IP session cap.
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    def post(self, request):
        if not settings.DEMO_EMBED_ENABLED:
            return error_response("Not found", ErrorCode.NOT_FOUND, 404)
        try:
            length = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        if length > SESSION_MAX_BODY_BYTES:
            return error_response("Request too large", ErrorCode.INPUT_TOO_LARGE, 413)
        data = request.data if isinstance(request.data, dict) else {}
        try:
            session = session_service.start_demo_session(
                data.get("public_id"),
                get_client_ip(request),
                language=data.get("language"),
            )
        except EmbedRefusal as refusal:
            return _refusal_response(refusal)
        return Response(session, status=status.HTTP_201_CREATED)


class EmbedProblemView(APIView):
    """GET /api/embed/problem/: the one problem this embed shows.

    The same payload the student problem-set view sends for this problem
    (handler configs included, hidden test cases, a hidden signature and an
    unshown reference solution left out). Embed tokens only; 404 while
    DEMO_EMBED_ENABLED is off.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not settings.DEMO_EMBED_ENABLED:
            return error_response("Not found", ErrorCode.NOT_FOUND, 404)
        scope = session_service.embed_scope_of(request)
        if scope is None:
            return error_response("Only for embed visitors", ErrorCode.FORBIDDEN, 403)
        problem = session_service.embed_problem(scope)
        if problem is None:
            return error_response("Not found", ErrorCode.NOT_FOUND, 404)
        return Response(problem)


class EmbedConsentView(APIView):
    """POST /api/embed/consent/: the visitor pressed Start on the notice.

    Records AI_PROCESSING consent (method in_app) for the embed visitor, and
    nothing else. Embed tokens only; 404 while DEMO_EMBED_ENABLED is off.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not settings.DEMO_EMBED_ENABLED:
            return error_response("Not found", ErrorCode.NOT_FOUND, 404)
        if session_service.embed_scope_of(request) is None:
            return error_response("Only for embed visitors", ErrorCode.FORBIDDEN, 403)
        consent = ConsentService.grant_consent(
            user=request.user,
            consent_type=ConsentType.AI_PROCESSING,
            ip_address=get_client_ip(request),
            consent_method=ConsentMethod.IN_APP,
        )
        return Response(
            {
                "consent_type": consent.consent_type,
                "granted": consent.granted,
                "granted_at": consent.granted_at.isoformat(),
                "policy_version": consent.policy_version,
            },
            status=status.HTTP_201_CREATED,
        )
