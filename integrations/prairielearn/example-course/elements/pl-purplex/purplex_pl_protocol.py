"""Signed launch and score tokens between PrairieLearn and Purplex (version 1).

This module has NO Purplex or Django imports on purpose: the PrairieLearn
element (``pl-purplex``) carries a verbatim copy, and both sides check
themselves against the same test vectors (``pl_protocol_vectors.json``, next
to this file). Python standard library only.

Two tokens, both signed with a key the PrairieLearn course and Purplex share
(one per integration, several at once while rotating, named by ``kid``):

- **Launch token** (``pxl1.``): made by the element's server-side ``render()``
  and handed to the Purplex iframe with ``postMessage``; Purplex verifies it
  when it opens an identified session. It names the student (PrairieLearn
  ``uid``), the variant, the embed and the question, with a single-use nonce
  and a short expiry.
- **Score token** (``pxs1.``): made by Purplex after grading and relayed by
  the iframe (``SPLICE.reportScoreAndState``'s ``score_token``); the
  element's ``grade()`` verifies it and sets the PrairieLearn score. It
  repeats the launch's student, variant, embed and question and its nonce,
  so it is valid for that one student, variant and question only.

Byte format (both tokens)::

    token          = prefix "." body "." mac
    prefix         = "pxl1" (launch) / "pxs1" (score)
    body           = base64url(json), no padding
    json           = UTF-8 JSON object, written with sort_keys=True,
                     separators=(",", ":"), ensure_ascii=True
    mac            = base64url(HMAC-SHA256(key, ASCII(prefix "." body))),
                     no padding
    key            = HMAC-SHA256(UTF-8(shared secret), label)
    label          = b"purplex.pl.launch.v1" (launch) /
                     b"purplex.pl.score.v1" (score)

The MAC covers the exact bytes received, so a verifier never re-serialises
JSON. The two labels make a launch token useless as a score token and the
other way round, even under the same shared secret.

Launch claims: ``v`` (1), ``kid``, ``embed`` (Purplex embed public id),
``uid``, ``variant``, ``question``, ``course_instance``, ``assessment``
(strings; the last three may be empty), ``nonce`` (16 to 64 URL-safe
characters), ``iat`` and ``exp`` (Unix seconds).

Score claims: ``v`` (1), ``kid``, ``embed``, ``uid``, ``variant``,
``question``, ``course_instance``, ``assessment``, ``nonce`` (the launch's),
``submission`` (Purplex submission id), ``score`` (integer 0..100) and
``iat`` (Unix seconds).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
import time
from collections.abc import Callable, Mapping
from typing import Any

VERSION = 1
LAUNCH_PREFIX = "pxl1"
SCORE_PREFIX = "pxs1"
LAUNCH_KEY_LABEL = b"purplex.pl.launch.v1"
SCORE_KEY_LABEL = b"purplex.pl.score.v1"

# Longest token either side accepts (a launch with a 255-character uid and
# question fits in well under 2 KB).
MAX_TOKEN_CHARS = 4096
# Longest a launch may be valid for (exp - iat), and the clock skew allowed.
MAX_LAUNCH_TTL_SECONDS = 600
DEFAULT_LAUNCH_TTL_SECONDS = 300
CLOCK_LEEWAY_SECONDS = 60
# Default age after which the element refuses a score token.
DEFAULT_SCORE_MAX_AGE_SECONDS = 24 * 60 * 60
MAX_FIELD_CHARS = 255

_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_KID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]*$")

_IDENTITY_FIELDS = (
    "embed",
    "uid",
    "variant",
    "question",
    "course_instance",
    "assessment",
)
# Identity fields that must not be empty.
_REQUIRED_IDENTITY = ("embed", "uid", "variant")

SecretLookup = Mapping[str, str] | Callable[[str], "str | None"]


class TokenError(ValueError):
    """The token is malformed, forged, expired or for something else.

    ``reason`` is a short fixed code (never the token or the key), safe to
    log: malformed, prefix, kid, signature, claims, version, expired,
    not_yet_valid, lifetime, mismatch.
    """

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


def derive_key(secret: str, label: bytes) -> bytes:
    """The signing key for one token kind from the shared secret."""
    return hmac.new(secret.encode("utf-8"), label, hashlib.sha256).digest()


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    if not _B64URL_RE.match(text) or len(text) % 4 == 1:
        raise TokenError("malformed", "not base64url")
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as error:
        raise TokenError("malformed", "not base64url") from error
    # Only the canonical encoding is accepted (no alternative spellings of
    # the same bytes).
    if _b64encode(raw) != text:
        raise TokenError("malformed", "non-canonical base64url")
    return raw


def _sign(prefix: str, claims: Mapping[str, Any], key: bytes) -> str:
    body = _b64encode(
        json.dumps(
            dict(claims), sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
    )
    signing_input = f"{prefix}.{body}".encode("ascii")
    mac = hmac.new(key, signing_input, hashlib.sha256).digest()
    return f"{prefix}.{body}.{_b64encode(mac)}"


def _split(prefix: str, token: Any) -> tuple[str, str, dict[str, Any]]:
    """(body, mac, unverified claims) of a token, checking only its shape."""
    if not isinstance(token, str) or len(token) > MAX_TOKEN_CHARS:
        raise TokenError("malformed", "not a token")
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenError("malformed", "expected three parts")
    if parts[0] != prefix:
        raise TokenError("prefix", "wrong token kind")
    body, mac = parts[1], parts[2]
    try:
        claims = json.loads(_b64decode(body).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        if isinstance(error, TokenError):
            raise
        raise TokenError("malformed", "body is not JSON") from error
    if not isinstance(claims, dict):
        raise TokenError("malformed", "body is not an object")
    return body, mac, claims


def _lookup(secrets_by_kid: SecretLookup, kid: Any) -> str:
    if not isinstance(kid, str) or not _KID_RE.match(kid):
        raise TokenError("kid", "missing or malformed key id")
    if callable(secrets_by_kid):
        secret = secrets_by_kid(kid)
    else:
        secret = secrets_by_kid.get(kid)
    if not secret:
        raise TokenError("kid", "unknown key id")
    return secret


def _verify(
    prefix: str, label: bytes, token: Any, secrets_by_kid: SecretLookup
) -> dict[str, Any]:
    body, mac, claims = _split(prefix, token)
    secret = _lookup(secrets_by_kid, claims.get("kid"))
    expected = hmac.new(
        derive_key(secret, label),
        f"{prefix}.{body}".encode("ascii"),
        hashlib.sha256,
    ).digest()
    try:
        given = _b64decode(mac)
    except TokenError as error:
        raise TokenError("signature", "bad signature") from error
    if not hmac.compare_digest(expected, given):
        raise TokenError("signature", "bad signature")
    if claims.get("v") != VERSION:
        raise TokenError("version", "unsupported version")
    return claims


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_identity(claims: Mapping[str, Any]) -> None:
    for field in _IDENTITY_FIELDS:
        value = claims.get(field)
        if not isinstance(value, str) or len(value) > MAX_FIELD_CHARS:
            raise TokenError("claims", f"{field} must be a string")
    for field in _REQUIRED_IDENTITY:
        if not claims[field]:
            raise TokenError("claims", f"{field} must not be empty")
    nonce = claims.get("nonce")
    if not isinstance(nonce, str) or not _NONCE_RE.match(nonce):
        raise TokenError("claims", "nonce must be 16-64 URL-safe characters")


def new_nonce() -> str:
    """A fresh launch nonce (128 bits)."""
    return secrets.token_urlsafe(16)


# ─── Launch (signed by the element, verified by Purplex) ───────────────────


def sign_launch(
    secret: str,
    kid: str,
    *,
    embed: str,
    uid: str,
    variant: str,
    question: str = "",
    course_instance: str = "",
    assessment: str = "",
    nonce: str | None = None,
    iat: int | None = None,
    ttl: int = DEFAULT_LAUNCH_TTL_SECONDS,
) -> str:
    """A launch token for one render of the element (element side).

    Args:
        secret: The shared secret of key ``kid``.
        kid: Key id, as Purplex's admin showed it.
        embed: The Purplex embed's public id.
        uid: ``data["options"]["user"]["uid"]`` of the student.
        variant: Identifies the variant, e.g. ``str(data["variant_seed"])``.
        question, course_instance, assessment: Whatever the course passes
            (PrairieLearn does not give question code these ids); may be "".
        nonce: Defaults to a fresh random one; pass one only in tests.
        iat: Issue time (Unix seconds); defaults to now.
        ttl: Seconds until expiry, at most MAX_LAUNCH_TTL_SECONDS.
    """
    issued = int(time.time()) if iat is None else int(iat)
    claims = {
        "v": VERSION,
        "kid": kid,
        "embed": embed,
        "uid": uid,
        "variant": str(variant),
        "question": question,
        "course_instance": course_instance,
        "assessment": assessment,
        "nonce": new_nonce() if nonce is None else nonce,
        "iat": issued,
        "exp": issued + int(ttl),
    }
    _check_identity(claims)
    if not 0 < int(ttl) <= MAX_LAUNCH_TTL_SECONDS:
        raise TokenError("lifetime", "ttl out of range")
    return _sign(LAUNCH_PREFIX, claims, derive_key(secret, LAUNCH_KEY_LABEL))


def peek_kid(token: Any) -> str | None:
    """The key id a token names, UNVERIFIED (to pick the key), or None."""
    try:
        _, _, claims = _split(LAUNCH_PREFIX, token)
    except TokenError:
        return None
    kid = claims.get("kid")
    return kid if isinstance(kid, str) and _KID_RE.match(kid) else None


def verify_launch(
    token: Any, secrets_by_kid: SecretLookup, *, now: int | None = None
) -> dict[str, Any]:
    """Claims of a genuine, current launch token (Purplex side).

    Checks the signature, version, field types, ``iat <= now + leeway``,
    ``now < exp + leeway`` and ``exp - iat <= MAX_LAUNCH_TTL_SECONDS``. Does
    NOT check the nonce was unused or the embed is the expected one: the
    caller does.

    Raises:
        TokenError: With ``reason`` saying why.
    """
    claims = _verify(LAUNCH_PREFIX, LAUNCH_KEY_LABEL, token, secrets_by_kid)
    _check_identity(claims)
    iat, exp = claims.get("iat"), claims.get("exp")
    if not _is_int(iat) or not _is_int(exp):
        raise TokenError("claims", "iat and exp must be integers")
    current = int(time.time()) if now is None else int(now)
    if exp - iat > MAX_LAUNCH_TTL_SECONDS or exp <= iat:
        raise TokenError("lifetime", "launch valid for too long")
    if iat > current + CLOCK_LEEWAY_SECONDS:
        raise TokenError("not_yet_valid", "issued in the future")
    if current >= exp + CLOCK_LEEWAY_SECONDS:
        raise TokenError("expired", "launch expired")
    return claims


# ─── Score (signed by Purplex, verified by the element) ────────────────────


def sign_score(
    secret: str,
    launch_claims: Mapping[str, Any],
    *,
    score: int,
    submission: str,
    iat: int | None = None,
) -> str:
    """A score token bound to one verified launch (Purplex side).

    Args:
        secret: The shared secret of the launch's key (``launch_claims["kid"]``).
        launch_claims: The verified launch the session was opened with.
        score: 0..100 (Purplex's integer score).
        submission: The Purplex submission id the score belongs to.
        iat: Issue time (Unix seconds); defaults to now.
    """
    if not _is_int(score) or not 0 <= score <= 100:
        raise TokenError("claims", "score must be an integer 0..100")
    claims = {field: launch_claims[field] for field in _IDENTITY_FIELDS}
    claims.update(
        {
            "v": VERSION,
            "kid": launch_claims["kid"],
            "nonce": launch_claims["nonce"],
            "submission": str(submission),
            "score": score,
            "iat": int(time.time()) if iat is None else int(iat),
        }
    )
    _check_identity(claims)
    return _sign(SCORE_PREFIX, claims, derive_key(secret, SCORE_KEY_LABEL))


def verify_score(
    token: Any,
    secrets_by_kid: SecretLookup,
    *,
    embed: str,
    uid: str,
    variant: str,
    question: str = "",
    course_instance: str = "",
    assessment: str = "",
    now: int | None = None,
    max_age: int | None = DEFAULT_SCORE_MAX_AGE_SECONDS,
) -> dict[str, Any]:
    """Claims of a genuine score token for this student and variant (element side).

    The element calls this in ``grade()`` with the values it knows itself
    (never ones taken from the browser): its embed id, the variant owner's
    ``uid``, the variant and its own question, course-instance and assessment
    labels, so a token earned by another student, in another variant or for
    another question, course instance or assessment is refused.
    ``claims["score"] / 100`` is the PrairieLearn score.

    Raises:
        TokenError: With ``reason`` saying why (``mismatch`` when the token
            is genuine but for another student, variant, embed, question,
            course instance or assessment).
    """
    claims = _verify(SCORE_PREFIX, SCORE_KEY_LABEL, token, secrets_by_kid)
    _check_identity(claims)
    score, iat = claims.get("score"), claims.get("iat")
    if not _is_int(score) or not 0 <= score <= 100:
        raise TokenError("claims", "score must be an integer 0..100")
    if not _is_int(iat) or not isinstance(claims.get("submission"), str):
        raise TokenError("claims", "iat and submission required")
    expected = {
        "embed": embed,
        "uid": uid,
        "variant": str(variant),
        "question": question,
        "course_instance": course_instance,
        "assessment": assessment,
    }
    for field, value in expected.items():
        if not hmac.compare_digest(
            str(claims[field]).encode("utf-8"), str(value).encode("utf-8")
        ):
            raise TokenError("mismatch", f"{field} does not match")
    current = int(time.time()) if now is None else int(now)
    if iat > current + CLOCK_LEEWAY_SECONDS:
        raise TokenError("not_yet_valid", "issued in the future")
    if max_age is not None and current - iat > max_age:
        raise TokenError("expired", "score token too old")
    return claims
