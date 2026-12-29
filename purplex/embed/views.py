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
in-embed consent endpoint (GET/POST /api/embed/consent/), the embed's problem
(GET /api/embed/problem/) and, for PrairieLearn embeds, the student's last
submission (GET /api/embed/last-submission/) and the score-token endpoint
(POST /api/embed/score/).
"""

import logging
from pathlib import Path

from csp.constants import HEADER
from csp.utils import build_policy
from django.conf import settings
from django.http import Http404, HttpResponse
from django.utils.decorators import method_decorator
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_safe
from django_ratelimit.decorators import ratelimit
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
from .services import prairielearn_service, session_service
from .services.demo_limits import EmbedRefusal

logger = logging.getLogger(__name__)

# The session request is {"public_id": "<22 characters>", "language": "es"},
# plus a launch token (at most pl_protocol.MAX_TOKEN_CHARS) for a PrairieLearn
# embed; anything much larger is not a real request.
SESSION_MAX_BODY_BYTES = 6 * 1024

# Tells the embed page it is a PrairieLearn embed (wait for a signed launch
# from the host instead of showing the demo notice).
PL_MODE_META = '<meta name="purplex-embed-mode" content="pl">'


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


def embed_frame_ancestors(
    mode: str = EmbedMode.DEMO, origins: list[str] | None = None
) -> list[str]:
    """Origins allowed to frame an embed of ``mode``.

    A PrairieLearn embed: only its integration's ``origins`` (``'none'``
    when it has none), never any other site, DEBUG or not.

    A demo embed: any HTTPS site. A SPLICE embed: any HTTP or HTTPS site,
    because SPLICE consumers include textbooks previewed over plain HTTP and
    the SPLICE catalog's own validator, which frames the page from an
    ``http://`` page (CSSPLICE/splice-catalog, src/public/iframeValidator.html);
    with ``https:`` alone it never receives a message and the check fails.
    The page holds no secret a framing page could read either way.
    """
    if mode == EmbedMode.PL:
        return list(origins or []) or ["'none'"]
    sources = ["https:"]
    if mode == EmbedMode.SPLICE:
        sources.append("http:")
    elif settings.DEBUG:
        sources.extend(DEBUG_FRAME_ANCESTORS)
    return sources


def embed_content_security_policy(
    mode: str = EmbedMode.DEMO, origins: list[str] | None = None
) -> str:
    """The site's policy (if any) with frame-ancestors set for embeds.

    CSPMiddleware does not overwrite a header the view already set, so the
    rest of the site keeps the configured policy unchanged.
    """
    policy = getattr(settings, "CONTENT_SECURITY_POLICY", None) or {}
    directives = dict(policy.get("DIRECTIVES", {}))
    directives["frame-ancestors"] = embed_frame_ancestors(mode, origins)
    return build_policy(config=directives)


# GET and HEAD: the SPLICE catalog checks that an entry's address is reachable
# with a HEAD request (CSSPLICE/splice-catalog, src/db/validators.ts).
@require_safe
@xframe_options_exempt
def embed_page(request, public_id: str) -> HttpResponse:
    """Serve the embed page: 404 while DEMO_EMBED_ENABLED is off or when no
    active embed has this id (for a PrairieLearn embed also while
    PRAIRIELEARN_EMBED_ENABLED is off or its integration is inactive)."""
    if not settings.DEMO_EMBED_ENABLED:
        raise Http404("Not found")
    embed = EmbedRepository.get_active_by_public_id(public_id)
    if embed is None:
        raise Http404("Not found")
    origins = None
    if embed.mode == EmbedMode.PL:
        integration = embed.pl_integration
        if not prairielearn_service.enabled() or not (
            integration and integration.active
        ):
            raise Http404("Not found")
        origins = integration.origins
    html = read_page()
    if html is None:
        response = HttpResponse(
            "Embed page not built", content_type="text/plain", status=503
        )
    else:
        if embed.mode == EmbedMode.PL:
            html = (
                html.replace("</head>", f"{PL_MODE_META}</head>", 1)
                if "</head>" in html
                else PL_MODE_META + html
            )
        response = HttpResponse(html, content_type="text/html")
    response[HEADER] = embed_content_security_policy(embed.mode, origins)
    return response


def _refusal_response(refusal: EmbedRefusal) -> Response:
    return Response(
        {"error": refusal.message, "code": refusal.code, **refusal.extra},
        status=refusal.status,
    )


class EmbedSessionView(APIView):
    """POST /api/embed/session/ {"public_id", "launch"?, "language"?}: start a
    visit.

    A PrairieLearn embed needs ``launch``, the signed launch token the
    PrairieLearn page handed the iframe (in the body, never in a URL): a
    verified launch gives an identified session (403 ``invalid_launch``
    otherwise); demo caps and the queue guard do not apply to it. Any other
    embed starts an anonymous demo visit, as below.

    Unauthenticated and CSRF-exempt (an APIView without SessionAuthentication
    never enforces CSRF): it creates a throwaway demo user and returns a
    signed token for ``Authorization: Embed <token>``. No Django session is
    created. POST only; bodies over SESSION_MAX_BODY_BYTES are refused before
    they are read.

    ``language`` (optional, default "en") is the visitor's language for AI
    feedback, one of session_service.EMBED_LANGUAGES; any other value is a
    400. For a PrairieLearn student it only seeds a new account: an existing
    account keeps the preference it has.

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
            session = session_service.start_session(
                data.get("public_id"),
                data.get("launch"),
                get_client_ip(request),
                language=data.get("language"),
            )
        except EmbedRefusal as refusal:
            return _refusal_response(refusal)
        return Response(session, status=status.HTTP_201_CREATED)


class EmbedProblemView(APIView):
    """GET /api/embed/problem/: the one problem this embed shows.

    The same payload the student problem-set view sends for this problem
    (handler configs included, hidden test cases, an unshown signature and an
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
        problem = session_service.embed_problem(scope, request.user)
        if problem is None:
            return error_response("Not found", ErrorCode.NOT_FOUND, 404)
        return Response(problem)


class EmbedConsentView(APIView):
    """/api/embed/consent/: the visitor's consent, inside the embed.

    Embed tokens only; 404 while DEMO_EMBED_ENABLED is off.

    Anonymous (demo, SPLICE) visitors: POST (body ignored) is Start on the
    notice and records AI_PROCESSING consent (method in_app), and nothing
    else: never RESEARCH_USE.

    Identified (PrairieLearn) students: GET returns what they decided and
    what the problem needs (``prairielearn_service.consent_status``); POST
    ``{"ai_processing": bool, "research_use": bool}`` records their answers
    through ConsentService (append-only; a refusal is a ``granted=False``
    record and blocks nothing but AI grading).
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not settings.DEMO_EMBED_ENABLED:
            return error_response("Not found", ErrorCode.NOT_FOUND, 404)
        scope = session_service.embed_scope_of(request)
        if scope is None or scope.anonymous:
            return error_response(
                "Only for identified embed visitors", ErrorCode.FORBIDDEN, 403
            )
        return Response(prairielearn_service.consent_status(request.user, scope))

    def post(self, request):
        if not settings.DEMO_EMBED_ENABLED:
            return error_response("Not found", ErrorCode.NOT_FOUND, 404)
        scope = session_service.embed_scope_of(request)
        if scope is None:
            return error_response("Only for embed visitors", ErrorCode.FORBIDDEN, 403)
        if not scope.anonymous:
            try:
                status_now = prairielearn_service.record_consent(
                    request.user, scope, request.data, get_client_ip(request)
                )
            except EmbedRefusal as refusal:
                return _refusal_response(refusal)
            return Response(status_now, status=status.HTTP_201_CREATED)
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


@method_decorator(
    ratelimit(key="user", rate="60/m", method="GET", block=False), name="get"
)
class EmbedLastSubmissionView(APIView):
    """GET /api/embed/last-submission/: what the student last submitted here.

    ``{"submission": ...}``: their newest graded submission to the question
    of their launch, as it was reported when it was graded, or null.
    PrairieLearn visitors only (403 for any other embed token); 404 while
    DEMO_EMBED_ENABLED is off. Over the rate limit (the one of the Refute
    test endpoint) it still answers, but never runs a problem's code.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not settings.DEMO_EMBED_ENABLED:
            return error_response("Not found", ErrorCode.NOT_FOUND, 404)
        scope = session_service.embed_scope_of(request)
        if scope is None:
            return error_response("Only for embed visitors", ErrorCode.FORBIDDEN, 403)
        try:
            submission = prairielearn_service.last_submission(
                request.user, scope, may_run=not getattr(request, "limited", False)
            )
        except EmbedRefusal as refusal:
            return _refusal_response(refusal)
        return Response({"submission": submission})


class EmbedScoreView(APIView):
    """POST /api/embed/score/ {"submission_id": ...}: a signed score token.

    PrairieLearn visitors only (403 for any other embed token): the token
    for one of their completed submissions on the embed's problem, made
    during their current launch (404 otherwise). The page hands it to the
    PrairieLearn element as ``score_token``; the element's grade() verifies
    it. 404 while DEMO_EMBED_ENABLED is off.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not settings.DEMO_EMBED_ENABLED:
            return error_response("Not found", ErrorCode.NOT_FOUND, 404)
        scope = session_service.embed_scope_of(request)
        if scope is None:
            return error_response("Only for embed visitors", ErrorCode.FORBIDDEN, 403)
        data = request.data if isinstance(request.data, dict) else {}
        try:
            result = prairielearn_service.issue_score_token(
                request.user, scope, data.get("submission_id")
            )
        except EmbedRefusal as refusal:
            return _refusal_response(refusal)
        return Response(result)
