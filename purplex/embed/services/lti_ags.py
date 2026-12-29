"""Posting a score to an LTI platform's gradebook: Assignment and Grade
Services (AGS) 2.0.

Only the protocol. Which score is sent, when, and what follows from a refusal
is in ``lti_grade_service``.

Purplex asks the platform for an access token with a statement it signs with
its own key (OAuth 2.0 client credentials, RFC 7523) and posts the score to
the gradebook column's address with it. Tokens and signed statements are never
logged or stored outside the cache.
"""

import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import jwt
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured

from purplex.embed.models import SCORE_SCOPE, LtiRegistration

from . import lti_http, lti_keys

SCORE_MAXIMUM = 100
SCORE_CONTENT_TYPE = "application/vnd.ims.lis.v1.score+json"

_ASSERTION_TTL_SECONDS = 5 * 60
_ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
# A kept token is not used in its last minute, and never kept for longer than
# this whatever the platform says.
_TOKEN_MARGIN_SECONDS = 60
_TOKEN_KEEP_SECONDS = 60 * 60

_CANVAS = "canvas"
_CANVAS_SUBMISSION = "https://canvas.instructure.com/lti/submission"

_MAX_REASON_CHARS = 200


class PlatformRefused(Exception):
    """The platform answered, and the answer is no. The message is for staff:
    the status and what the platform said."""

    def __init__(self, step: str, response: lti_http.PlatformResponse):
        self.status = response.status
        self.reason = _reason_in(response)
        super().__init__(f"{step}: {self.status} {self.reason}".strip())


class TokenRefused(PlatformRefused):
    """No access token: a matter between Purplex and the platform (its key,
    its scopes), not of one grade."""


class ScoreRefused(PlatformRefused):
    @property
    def is_throttled(self) -> bool:
        """Whether the platform only wants fewer requests. Canvas says so with
        a 403 unless its administrator turned 429 on."""
        return self.status == 429 or (
            self.status == 403 and "rate limit" in self.reason.lower()
        )

    @property
    def is_unpublished(self) -> bool:
        """Whether Canvas takes no scores because the assignment is not
        published at the moment (its text is the same in every language)."""
        return self.status == 422 and "unpublished" in self.reason.lower()


def _reason_in(response: lti_http.PlatformResponse) -> str:
    """What a refusal says, short and on one line; "" when it does not."""
    text = response.body.decode("utf-8", "replace")
    try:
        said = json.loads(text)
    except ValueError:
        # A page of HTML says nothing of use.
        said = "" if "<" in text else text
    # OAuth: error_description or error. Canvas: errors.message.
    while isinstance(said, dict | list):
        if isinstance(said, list):
            said = said[0] if said else ""
        else:
            said = next(
                (
                    said[name]
                    for name in ("error_description", "message", "errors", "error")
                    if said.get(name)
                ),
                "",
            )
    # What the database does not store: NUL, and half of a surrogate pair (JSON
    # may have one, say of an emoji cut in two).
    text = str(said or "").replace("\x00", " ")
    text = text.encode("utf-8", "replace").decode("utf-8")
    return " ".join(text.split())[:_MAX_REASON_CHARS]


# ─── Access token ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AccessToken:
    value: str = field(repr=False)
    expires_in: int
    # As the platform lists them; empty when it does not.
    scopes: list[str]


def _tool_key() -> lti_keys.ToolKey:
    key = lti_keys.tool_key()
    if key is None:
        raise ImproperlyConfigured("LTI_TOOL_PRIVATE_KEY is not set")
    return key


def client_assertion(registration: LtiRegistration) -> str:
    """The statement that says to the platform's token address who we are.

    Raises:
        ImproperlyConfigured: LTI_TOOL_PRIVATE_KEY is unset or not usable.
    """
    key = _tool_key()
    now = int(time.time())
    claims = {
        "iss": registration.client_id,
        "sub": registration.client_id,
        "aud": registration.auth_token_url,
        "iat": now,
        "exp": now + _ASSERTION_TTL_SECONDS,
        "jti": secrets.token_urlsafe(24),
    }
    return jwt.encode(
        claims,
        key.private_key,
        algorithm=lti_keys.ALGORITHM,
        headers={"kid": key.kid},
    )


def request_access_token(registration: LtiRegistration) -> AccessToken:
    """A new access token for posting scores.

    Raises:
        TokenRefused: The platform gives none.
        PlatformAddressRefused, PlatformUnavailable: See ``lti_http.request``.
        ImproperlyConfigured: LTI_TOOL_PRIVATE_KEY is unset or not usable.
    """
    response = lti_http.request(
        registration,
        "POST",
        registration.auth_token_url,
        headers={"Accept": "application/json"},
        data={
            "grant_type": "client_credentials",
            "client_assertion_type": _ASSERTION_TYPE,
            "client_assertion": client_assertion(registration),
            "scope": SCORE_SCOPE,
        },
    )
    if not 200 <= response.status < 300:
        raise TokenRefused("No access token", response)
    answer = response.json()
    value = answer.get("access_token") if isinstance(answer, dict) else None
    if not isinstance(value, str) or not value:
        raise lti_http.PlatformUnavailable("The answer has no access token in it")
    lifetime, scopes = answer.get("expires_in"), answer.get("scope")
    return AccessToken(
        value=value,
        expires_in=lifetime if isinstance(lifetime, int) else 0,
        scopes=scopes.split() if isinstance(scopes, str) else [],
    )


def _access_token(registration: LtiRegistration, *, renew: bool) -> str:
    """An access token, the one in the cache unless ``renew``."""
    # Another token address, client or key needs another token.
    source = [registration.auth_token_url, registration.client_id, _tool_key().kid]
    digest = hashlib.sha256(json.dumps(source).encode()).hexdigest()[:32]
    cache_key = f"lti:access:{registration.id}:{digest}"
    kept = None if renew else cache.get(cache_key)
    if kept:
        return kept
    token = request_access_token(registration)
    keep_for = min(token.expires_in - _TOKEN_MARGIN_SECONDS, _TOKEN_KEEP_SECONDS)
    if keep_for > 0:
        cache.set(cache_key, token.value, keep_for)
    return token.value


# ─── Score ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Score:
    """A person's score in one gradebook column."""

    # The platform's ID of the person (the ``sub`` of their launches).
    user_id: str
    # Out of SCORE_MAXIMUM.
    given: int
    # Later than that of any score sent before.
    timestamp: datetime
    # When the person first submitted graded work; None once the platform has
    # a score.
    first_submitted_at: datetime | None = None
    # ``LtiLaunch.platform_family``
    platform_family: str = ""


def _iso(moment: datetime) -> str:
    text = moment.astimezone(UTC).isoformat(timespec="milliseconds")
    return text.replace("+00:00", "Z")


def _canvas_submission(score: Score) -> dict[str, Any]:
    """What tells Canvas whether a score is another attempt.

    Canvas counts every score as a new attempt dated now, unless told
    otherwise. The first one is dated when the person did the work, so that it
    is not late because it was sent late, and is the same attempt when it is
    sent again. A better score only changes the grade: it must not use up the
    attempts of an assignment that limits them.
    """
    if score.first_submitted_at is not None:
        return {"submission": {"submittedAt": _iso(score.first_submitted_at)}}
    return {_CANVAS_SUBMISSION: {"new_submission": False}}


def score_body(score: Score) -> dict[str, Any]:
    body = {
        "userId": score.user_id,
        "scoreGiven": score.given,
        "scoreMaximum": SCORE_MAXIMUM,
        "activityProgress": "Completed",
        "gradingProgress": "FullyGraded",
        "timestamp": _iso(score.timestamp),
    }
    if score.platform_family == _CANVAS:
        body |= _canvas_submission(score)
    return body


def scores_url(lineitem_url: str) -> str:
    """Where a column takes scores: its path plus ``/scores``. Its query
    stays (Moodle's addresses have one)."""
    parts = urlsplit(lineitem_url)
    return urlunsplit(
        parts._replace(path=f"{parts.path.rstrip('/')}/scores", fragment="")
    )


def post_score(registration: LtiRegistration, lineitem_url: str, score: Score) -> None:
    """Put a score in the platform's gradebook.

    Raises:
        ScoreRefused: The platform does not take it.
        TokenRefused: See ``request_access_token``, as for the rest.
        PlatformAddressRefused, PlatformUnavailable: See ``lti_http.request``.
        ImproperlyConfigured: LTI_TOOL_PRIVATE_KEY is unset or not usable.
    """
    url = scores_url(lineitem_url)
    body = json.dumps(score_body(score)).encode()
    # A 401 may only mean that the kept token is no longer good.
    for renew in (False, True):
        token = _access_token(registration, renew=renew)
        response = lti_http.request(
            registration,
            "POST",
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": SCORE_CONTENT_TYPE,
            },
            data=body,
        )
        if response.status != 401:
            break
    if not 200 <= response.status < 300:
        raise ScoreRefused("Score refused", response)
