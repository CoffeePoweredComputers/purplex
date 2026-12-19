"""Signed visitor tokens for embeds ("Authorization: Embed <token>").

A token is an HS256 JWT carrying the visitor's user id (``sub``), the embed's
public id (``embed``), the scope it may act in (``scope``: the problem slug
and the embed mode), ``iat`` and ``exp``. The key is derived from
EMBED_TOKEN_SECRET (or SECRET_KEY when that is unset) with a label of its own,
so no other HMAC Purplex signs can be replayed as an embed token.

This module only signs and verifies; whether the embed is still active and
the user still exists is checked by ``session_service.authenticate``.
"""

import hashlib
import hmac
import time
from typing import Any

import jwt
from django.conf import settings

ALGORITHM = "HS256"
_KEY_LABEL = b"purplex.embed.visitor-token.v1"
_REQUIRED_CLAIMS = ["sub", "embed", "scope", "iat", "exp"]


class InvalidEmbedToken(Exception):
    """The token is malformed, tampered with, expired, or no longer valid."""


def _signing_key() -> bytes:
    base = settings.EMBED_TOKEN_SECRET or settings.SECRET_KEY
    return hmac.new(base.encode(), _KEY_LABEL, hashlib.sha256).digest()


def mint(user_id: int, public_id: str, scope: dict[str, Any]) -> str:
    """Sign a token for ``user_id`` in embed ``public_id``."""
    issued_at = int(time.time())
    claims = {
        "sub": str(user_id),
        "embed": public_id,
        "scope": scope,
        "iat": issued_at,
        "exp": issued_at + settings.EMBED_TOKEN_TTL_SECONDS,
    }
    return jwt.encode(claims, _signing_key(), algorithm=ALGORITHM)


def decode(token: str) -> dict[str, Any]:
    """Verify a token's signature and expiry and return its claims.

    Raises:
        InvalidEmbedToken: Anything wrong with the token.
    """
    try:
        claims = jwt.decode(
            token,
            _signing_key(),
            algorithms=[ALGORITHM],
            options={"require": _REQUIRED_CLAIMS},
        )
    except jwt.InvalidTokenError as error:
        raise InvalidEmbedToken(str(error)) from error

    scope = claims.get("scope")
    if (
        not str(claims["sub"]).isdigit()
        or not isinstance(claims["embed"], str)
        or not isinstance(scope, dict)
        or not isinstance(scope.get("problem"), str)
    ):
        raise InvalidEmbedToken("Malformed claims")
    return claims
