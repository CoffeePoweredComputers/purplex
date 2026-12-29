"""The OpenID Connect half of an LTI 1.3 launch: what Purplex signs and what
it checks. No database access here; ``lti_service`` turns a verified launch
into an account and a session.

- The **state** is a short-lived token Purplex signs when a login starts. It
  carries the nonce, so nothing is stored for an unauthenticated request.
- The **id_token** is the platform's signed statement of who opens what. It
  is accepted only when signed with RS256 by a key of the platform's own key
  set, for this client, now, with this login's nonce, and only as an LTI 1.3
  resource link launch.

A refusal is a ``LaunchError`` with a fixed reason code. Neither token is
ever part of an error or a log line.
"""

import hashlib
import hmac
import logging
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import jwt
from django.conf import settings
from django.core.cache import cache

from purplex.embed.models import LtiRegistration

from . import lti_http

logger = logging.getLogger(__name__)

STATE_TTL_SECONDS = 10 * 60
_STATE_ALGORITHM = "HS256"
_STATE_KEY_LABEL = b"purplex.embed.lti-state.v1"

ID_TOKEN_ALGORITHM = "RS256"
MAX_ID_TOKEN_CHARS = 32 * 1024
CLOCK_LEEWAY_SECONDS = 60
MIN_PLATFORM_KEY_BITS = 2048

# The platform's key set is kept a day but asked for again after an hour, so
# launches survive a platform that is briefly down and a withdrawn key does
# not stay valid. A key ID not in it asks for it again, unless it was fetched
# within the last minute, and one request at a time: forged tokens cannot make
# Purplex flood a platform.
_KEYS_KEEP_SECONDS = 24 * 60 * 60
_KEYS_FRESH_SECONDS = 60 * 60
_KEYS_RETRY_SECONDS = 60
# After a failed fetch, no new one for this long.
_KEYS_FAILED_SECONDS = 10
# While one request fetches the set, the others use the keys they know, or wait
# this long for its answer. The lock ends by itself if that request dies.
_KEYS_WAIT_SECONDS = 3
_KEYS_POLL_SECONDS = 0.05
_KEYS_LOCK_SECONDS = 30

_CLAIM = "https://purl.imsglobal.org/spec/lti/claim/"
_AGS_CLAIM = "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint"
LTI_VERSION = "1.3.0"
RESOURCE_LINK_REQUEST = "LtiResourceLinkRequest"
_MAX_ID_CHARS = 255
_MAX_ROLES = 50
_MAX_LINEITEM_CHARS = 2000
_MAX_FAMILY_CHARS = 64


class LaunchError(Exception):
    """A login or launch that is refused; ``reason`` is a fixed code."""

    def __init__(self, reason: str, registration_id: int | None = None):
        super().__init__(reason)
        self.reason = reason
        # Whose launch it is, when a signature vouches for that much.
        self.registration_id = registration_id


# ─── State ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LoginState:
    registration_id: int
    nonce: str
    # Name of the frame that keeps the state in the browser (LTI Platform
    # Storage), or "" when the platform offers none.
    storage_target: str


def _state_key() -> bytes:
    base = settings.EMBED_TOKEN_SECRET or settings.SECRET_KEY
    return hmac.new(base.encode(), _STATE_KEY_LABEL, hashlib.sha256).digest()


def mint_state(registration_id: int, storage_target: str = "") -> tuple[str, str]:
    """A signed state for one login, and the nonce it carries."""
    nonce = secrets.token_urlsafe(24)
    now = int(time.time())
    claims = {
        "reg": registration_id,
        "nonce": nonce,
        "target": storage_target,
        "iat": now,
        "exp": now + STATE_TTL_SECONDS,
    }
    return jwt.encode(claims, _state_key(), algorithm=_STATE_ALGORITHM), nonce


def read_state(signed_state: Any) -> LoginState:
    """The login a state was signed for.

    Raises:
        LaunchError: ``state`` (absent, forged) or ``state_expired``.
    """
    if not isinstance(signed_state, str) or not signed_state:
        raise LaunchError("state")
    try:
        claims = jwt.decode(
            signed_state,
            _state_key(),
            algorithms=[_STATE_ALGORITHM],
            options={"verify_exp": False, "require": ["reg", "nonce", "exp"]},
        )
    except jwt.InvalidTokenError as error:
        raise LaunchError("state") from error
    if claims["exp"] <= time.time():
        raise LaunchError("state_expired", claims["reg"])
    return LoginState(claims["reg"], claims["nonce"], claims.get("target", ""))


def state_digest(signed_state: str) -> str:
    """SHA-256 of a state: what is stored and compared instead of the state."""
    # surrogatepass: any text a request can carry has a digest.
    return hashlib.sha256(signed_state.encode("utf-8", "surrogatepass")).hexdigest()


# ─── The platform's keys ───────────────────────────────────────────────────


def _usable_keys(key_set: Any) -> dict[str, dict[str, Any]]:
    """The RSA signing keys of a JWKS document, by key ID."""
    keys = key_set.get("keys") if isinstance(key_set, dict) else None
    return {
        key["kid"]: key
        for key in (keys if isinstance(keys, list) else [])
        if isinstance(key, dict)
        and isinstance(key.get("kid"), str)
        and key.get("kty") == "RSA"
        and key.get("use", "sig") == "sig"
        and key.get("alg", ID_TOKEN_ALGORITHM) == ID_TOKEN_ALGORITHM
    }


def fetch_platform_keys(registration: LtiRegistration) -> dict[str, dict[str, Any]]:
    """The platform's keys as it publishes them now, by key ID.

    Raises:
        PlatformUnavailable: No answer, or no usable key in it.
        PlatformAddressRefused: See ``lti_http.request``.
    """
    response = lti_http.request(registration, "GET", registration.key_set_url)
    keys = _usable_keys(response.json()) if response.status == 200 else {}
    if not keys:
        raise lti_http.PlatformUnavailable(f"status {response.status}, no usable key")
    return keys


def _fetch_keys(registration: LtiRegistration) -> dict[str, dict[str, Any]] | None:
    try:
        return fetch_platform_keys(registration)
    except (lti_http.PlatformAddressRefused, lti_http.PlatformUnavailable) as error:
        logger.warning(
            "LTI key set unavailable: registration=%s problem=%s",
            registration.id,
            error,
        )
        return None


def _needs_fetch(known: dict[str, Any], kid: str) -> bool:
    age = time.time() - known["fetched_at"]
    return age > _KEYS_FRESH_SECONDS or (
        kid not in known["keys"] and age > _KEYS_RETRY_SECONDS
    )


def _platform_key(registration: LtiRegistration, kid: str) -> dict[str, Any]:
    url_digest = hashlib.sha256(registration.key_set_url.encode()).hexdigest()[:16]
    cache_key = f"lti:keys:{registration.id}:{url_digest}"
    failed_key, lock_key = f"{cache_key}:failed", f"{cache_key}:lock"

    def known_keys() -> dict[str, Any]:
        return cache.get(cache_key) or {"keys": {}, "fetched_at": 0}

    known = known_keys()
    if _needs_fetch(known, kid) and not cache.get(failed_key):
        if cache.add(lock_key, True, _KEYS_LOCK_SECONDS):
            try:
                # Again: the last fetch may have ended a moment ago.
                known = known_keys()
                if _needs_fetch(known, kid) and not cache.get(failed_key):
                    keys = _fetch_keys(registration)
                    if keys is None:
                        cache.set(failed_key, True, _KEYS_FAILED_SECONDS)
                    else:
                        known = {"keys": keys, "fetched_at": time.time()}
                        cache.set(cache_key, known, _KEYS_KEEP_SECONDS)
            finally:
                cache.delete(lock_key)
        elif kid not in known["keys"]:
            give_up_at = time.monotonic() + _KEYS_WAIT_SECONDS
            while cache.get(lock_key) and time.monotonic() < give_up_at:
                time.sleep(_KEYS_POLL_SECONDS)
            known = known_keys()
    if kid in known["keys"]:
        return known["keys"][kid]
    raise LaunchError("kid" if known["keys"] else "keys_unavailable")


# ─── id_token ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LaunchClaims:
    """What a verified id_token says, as far as Purplex uses it."""

    sub: str
    deployment_id: str
    resource_link_id: str
    target_link_uri: str
    roles: list[str]
    # "" when the platform does not send them.
    name: str
    email: str
    # The link's gradebook column, "" when it has none, and what the tool may
    # do with it (Assignment and Grade Services).
    lineitem_url: str
    ags_scopes: list[str]
    # The platform's product, "canvas" say; "" when it does not name one.
    platform_family: str
    issued_at: datetime


# In the order PyJWT raises them; the first match names the reason.
_TOKEN_REASONS: tuple[tuple[type[Exception], str], ...] = (
    (jwt.ExpiredSignatureError, "expired"),
    (jwt.ImmatureSignatureError, "not_yet_valid"),
    (jwt.InvalidIssuerError, "iss"),
    (jwt.InvalidAudienceError, "aud"),
    (jwt.MissingRequiredClaimError, "claims"),
    (jwt.InvalidSignatureError, "signature"),
)


def _decode(registration: LtiRegistration, id_token: Any) -> dict[str, Any]:
    if (
        not isinstance(id_token, str)
        or not id_token
        or len(id_token) > MAX_ID_TOKEN_CHARS
    ):
        raise LaunchError("id_token")
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.InvalidTokenError as error:
        raise LaunchError("id_token") from error
    # Before any key is looked up: never let the token choose how it is checked.
    if header.get("alg") != ID_TOKEN_ALGORITHM:
        raise LaunchError("alg")
    if not isinstance(header.get("kid"), str):
        raise LaunchError("kid")
    jwk = _platform_key(registration, header["kid"])
    try:
        key = jwt.PyJWK.from_dict(jwk, algorithm=ID_TOKEN_ALGORITHM).key
        if key.key_size < MIN_PLATFORM_KEY_BITS:
            raise LaunchError("weak_key")
        return jwt.decode(
            id_token,
            key,
            algorithms=[ID_TOKEN_ALGORITHM],
            audience=registration.client_id,
            issuer=registration.issuer,
            leeway=CLOCK_LEEWAY_SECONDS,
            options={"require": ["iss", "aud", "sub", "exp", "iat", "nonce"]},
        )
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError) as error:
        for kind, reason in _TOKEN_REASONS:
            if isinstance(error, kind):
                raise LaunchError(reason) from error
        raise LaunchError("id_token") from error


def _identifier(value: Any, reason: str) -> str:
    """A required id: refused when absent or longer than LTI allows."""
    if (
        not isinstance(value, str)
        or not value
        or len(value) > _MAX_ID_CHARS
        or "\x00" in value
    ):
        raise LaunchError(reason)
    return value


def _optional_text(value: Any, limit: int) -> str:
    """Optional text, dropped (never refused) when it cannot be stored."""
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        return ""
    return value.strip()


def _strings(value: Any) -> list[str]:
    items = value if isinstance(value, list) else []
    return [
        item
        for item in items[:_MAX_ROLES]
        if isinstance(item, str) and len(item) <= _MAX_ID_CHARS and "\x00" not in item
    ]


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def verify_id_token(
    registration: LtiRegistration, id_token: Any, nonce: str
) -> LaunchClaims:
    """What a platform's id_token says, once it is proven to be the
    platform's, for Purplex, for this login, and a resource link launch.

    Raises:
        LaunchError: Anything wrong with it.
    """
    claims = _decode(registration, id_token)
    # PyJWT accepts a list that contains the client: then the platform must
    # also say that the token was issued to this client.
    several = isinstance(claims["aud"], list) and len(claims["aud"]) > 1
    if (several or "azp" in claims) and claims.get("azp") != registration.client_id:
        raise LaunchError("azp")
    if not hmac.compare_digest(str(claims["nonce"]).encode(), nonce.encode()):
        raise LaunchError("nonce")
    if claims.get(f"{_CLAIM}version") != LTI_VERSION:
        raise LaunchError("version")
    if claims.get(f"{_CLAIM}message_type") != RESOURCE_LINK_REQUEST:
        raise LaunchError("message_type")

    target = claims.get(f"{_CLAIM}target_link_uri")
    ags = _mapping(claims.get(_AGS_CLAIM))
    return LaunchClaims(
        sub=_identifier(claims["sub"], "sub"),
        deployment_id=_identifier(claims.get(f"{_CLAIM}deployment_id"), "deployment"),
        resource_link_id=_identifier(
            _mapping(claims.get(f"{_CLAIM}resource_link")).get("id"), "resource_link"
        ),
        target_link_uri=target if isinstance(target, str) else "",
        roles=_strings(claims.get(f"{_CLAIM}roles")),
        name=_optional_text(claims.get("name"), _MAX_ID_CHARS),
        email=_optional_text(claims.get("email"), 254),
        lineitem_url=_optional_text(ags.get("lineitem"), _MAX_LINEITEM_CHARS),
        ags_scopes=_strings(ags.get("scope")),
        platform_family=_optional_text(
            _mapping(claims.get(f"{_CLAIM}tool_platform")).get("product_family_code"),
            _MAX_FAMILY_CHARS,
        ),
        issued_at=datetime.fromtimestamp(int(claims["iat"]), tz=UTC),
    )
