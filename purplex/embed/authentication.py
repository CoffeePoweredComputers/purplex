"""DRF authentication for ``Authorization: Embed <token>``."""

from rest_framework import authentication, exceptions

from .middleware import EMBED_AUTH_ATTR, embed_token


class EmbedAuthentication(authentication.BaseAuthentication):
    """Authenticate an embed visitor; ``request.auth`` is their EmbedScope.

    Returns None for any other Authorization scheme, so the authenticators
    after it run exactly as before. The token was verified, and the view and
    problem checked against its scope, by ``EmbedScopeMiddleware``; an Embed
    header that gate did not pass is refused here, so the class cannot be
    used without the gate.

    It deliberately has no ``authenticate_header``: being first in
    DEFAULT_AUTHENTICATION_CLASSES, one would turn every unauthenticated 403
    on the site into a 401.
    """

    def authenticate(self, request):
        django_request = getattr(request, "_request", request)
        if embed_token(django_request) is None:
            return None
        verified = getattr(django_request, EMBED_AUTH_ATTR, None)
        if verified is None:
            raise exceptions.AuthenticationFailed("Embed token not accepted here")
        return verified
