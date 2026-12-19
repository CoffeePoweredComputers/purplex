"""Deny-by-default gate for embed visitors, in front of every view.

An embed visitor can present two credentials:

- ``Authorization: Embed <token>``: only the views in ``EMBED_ALLOWED_VIEWS``,
  and only for the token's own problem. Everything else is 403, whatever kind
  of view it is (DRF or not), so a view added later is denied too. The token
  is verified here and the result handed to ``EmbedAuthentication``, which
  refuses an Embed header this gate did not pass.
- An SSE session token (``X-SSE-Token`` or ``?sse_token=``), which
  ``PurplexAuthentication`` accepts on any DRF view: an embed visitor's may
  only open their task stream.

Requests without either credential pass through untouched.
"""

import logging

from django.conf import settings
from django.http import JsonResponse

from purplex.users_app.services.authentication_service import AuthenticationService
from purplex.utils.error_codes import ErrorCode

from .scope import EMBED_ALLOWED_VIEWS, EMBED_SESSION_VIEW, SSE_STREAM_VIEW
from .services import session_service
from .services.token_service import InvalidEmbedToken

logger = logging.getLogger(__name__)

# Largest request body an embed visitor may send (the answer itself is capped
# at DEMO_MAX_INPUT_BYTES by the submit view).
EMBED_MAX_BODY_BYTES = 16 * 1024

# Attribute of the Django request carrying (user, EmbedScope) once verified.
EMBED_AUTH_ATTR = "embed_authentication"


def embed_token(request) -> str | None:
    """The token of an ``Authorization: Embed ...`` header, else None.

    A malformed Embed header yields "" (which never verifies), so it is
    refused rather than ignored.
    """
    parts = request.META.get("HTTP_AUTHORIZATION", "").split()
    if not parts or parts[0].lower() != "embed":
        return None
    return parts[1] if len(parts) == 2 else ""


def _refuse(status: int, message: str, code: str) -> JsonResponse:
    response = JsonResponse({"error": message, "code": code}, status=status)
    if status == 401:
        response["WWW-Authenticate"] = "Embed"
    return response


def _content_length(request) -> int:
    try:
        return int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return 0


class EmbedScopeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        url_name = match.url_name if match else None

        token = embed_token(request)
        if token is not None:
            if url_name == EMBED_SESSION_VIEW:
                return None
            return self._gate_embed_token(request, token, url_name, view_kwargs)

        if url_name != SSE_STREAM_VIEW:
            return self._gate_sse_token(request)
        return None

    def _gate_embed_token(self, request, token, url_name, view_kwargs):
        if not settings.DEMO_EMBED_ENABLED:
            return _refuse(404, "Not found", ErrorCode.NOT_FOUND)
        if url_name not in EMBED_ALLOWED_VIEWS:
            return _refuse(403, "Not available in an embed", ErrorCode.EMBED_SCOPE)
        if _content_length(request) > EMBED_MAX_BODY_BYTES:
            return _refuse(413, "Request too large", ErrorCode.INPUT_TOO_LARGE)
        try:
            user, scope = session_service.authenticate(token)
        except InvalidEmbedToken as error:
            # `error` is a PyJWT reason ("Signature has expired") or one of the
            # fixed messages in session_service; never the token or the key.
            logger.info(  # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
                "Embed token refused: %s", error
            )
            return _refuse(
                401, "Invalid or expired embed token", ErrorCode.INVALID_TOKEN
            )

        slug_kwarg = EMBED_ALLOWED_VIEWS[url_name]
        if slug_kwarg and view_kwargs.get(slug_kwarg) != scope.problem_slug:
            return _refuse(
                403, "This embed cannot reach that problem", ErrorCode.EMBED_SCOPE
            )
        setattr(request, EMBED_AUTH_ATTR, (user, scope))
        return None

    def _gate_sse_token(self, request):
        sse_token = request.META.get("HTTP_X_SSE_TOKEN") or request.GET.get("sse_token")
        if not sse_token:
            return None
        user = AuthenticationService.validate_sse_session(sse_token)
        if user is not None and session_service.is_embed_account(user):
            return _refuse(403, "Not available in an embed", ErrorCode.EMBED_SCOPE)
        return None
