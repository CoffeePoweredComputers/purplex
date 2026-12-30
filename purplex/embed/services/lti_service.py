"""LTI 1.3 embeds: from a platform's login request to an identified session.

Purplex is a tool of an LMS such as Canvas. The threat model and the set-up
are in docs/integrations/LTI.md; the token checks are in ``lti_oidc``.

1. ``begin_login``: the platform asks to open the tool. Purplex signs a state
   and has the browser keep it, in the platform's own storage (LTI Platform
   Storage) and, as a digest, in a cookie, then sends the browser to the
   platform.
2. ``complete_launch``: the platform sends the browser back with its signed
   id_token. The launch is recorded, and the browser goes on to the embed
   with a one-time code.
3. ``start_session``: the embed page trades the code for a visitor token, if
   it is the browser that started the login: the page reads the state back
   from the platform's storage, or the cookie comes with the request.
   Otherwise someone could have a victim's browser open their own launch.
   Checked here and not in step 2, because the code of a launch finished in
   one browser can be carried to another.

No cookie is needed when the platform offers storage. A launch that does not
verify gets no session (no anonymous fallback).
"""

import hashlib
import hmac
import logging
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

from purplex.embed.models import (
    SCORE_SCOPE,
    EmbedMode,
    LtiRegistration,
    origin_of,
)
from purplex.embed.repositories import (
    EmbedRepository,
    LtiRepository,
    NonceAlreadyUsed,
)
from purplex.users_app.repositories import UserRepository
from purplex.utils.error_codes import ErrorCode

from . import identified_service, lti_oidc
from .demo_limits import EmbedRefusal
from .lti_oidc import LaunchError

logger = logging.getLogger(__name__)

LOGIN_PATH = "/embed/lti/login/"
LAUNCH_PATH = "/embed/lti/launch/"
JWKS_PATH = "/embed/lti/jwks/"
SESSION_PATH = "/api/embed/session/"

CODE_TTL_SECONDS = 120

_STORAGE_TARGET_RE = re.compile(r"^[\w.-]{1,64}$", re.ASCII)
_EMBED_PATH_RE = re.compile(r"^/embed/([-\w]{1,32})/?$", re.ASCII)
# What an embed address may carry (docs/integrations/EMBED.md).
_EMBED_OPTIONS = ("height", "theme", "lang")
_MAX_HINT_CHARS = 8 * 1024


class LtiRefusal(EmbedRefusal):
    """A refused login or launch. ``registration`` is set once a signature
    (or, at login, an exact match) says whose it is: its pages may then frame
    the page that says so."""

    def __init__(self, message: str, registration: LtiRegistration | None = None):
        super().__init__(message)
        self.registration = registration


class InvalidLtiLaunch(LtiRefusal):
    """The visitor is not confirmed: the launch is missing, forged, expired,
    used before, or not started in this browser."""

    status = 403
    code = ErrorCode.INVALID_LAUNCH


class LtiNotFound(LtiRefusal):
    status = 404
    code = ErrorCode.NOT_FOUND


def enabled() -> bool:
    return bool(settings.DEMO_EMBED_ENABLED and settings.LTI_EMBED_ENABLED)


def _refuse_launch(
    reason: str, registration: LtiRegistration | None = None
) -> InvalidLtiLaunch:
    # ``reason`` is a fixed code (LaunchError.reason or one of the strings
    # below), never a token, state, code or anything about the person.
    logger.info(
        "LTI launch refused: registration=%s reason=%s",
        registration.id if registration else None,
        reason,
    )
    return InvalidLtiLaunch(
        "This launch is not valid. Reload the page to try again.", registration
    )


# ─── What a platform is told about the tool ────────────────────────────────


def tool_url(path: str = "") -> str:
    """An address of this tool as platforms and browsers know it.

    Raises:
        ImproperlyConfigured: LTI_TOOL_BASE_URL is unset.
    """
    if not settings.LTI_TOOL_BASE_URL:
        raise ImproperlyConfigured("LTI embeds need LTI_TOOL_BASE_URL")
    return f"{settings.LTI_TOOL_BASE_URL}{path}"


def embed_address(embed) -> str:
    """The address an instructor pastes into an assignment."""
    return tool_url(f"/embed/{embed.public_id}/")


def canvas_configuration() -> dict[str, Any]:
    """The JSON a Canvas administrator pastes into a new LTI developer key.

    ``target_link_uri`` is the launch address, because Canvas takes the
    redirect URI from it when it is given none. The address an assignment was
    given still says which embed a launch is for.

    Asks for as little as the tool needs: to post scores, and no name or
    email (``privacy_level``). The administrator can raise the privacy level;
    Purplex then keeps the name and email it is sent.
    """
    return {
        "title": "Purplex",
        "description": "Programming problems with automatic feedback",
        "oidc_initiation_url": tool_url(LOGIN_PATH),
        "target_link_uri": tool_url(LAUNCH_PATH),
        "public_jwk_url": tool_url(JWKS_PATH),
        "scopes": [SCORE_SCOPE],
        "extensions": [
            {
                "platform": "canvas.instructure.com",
                "tool_id": "purplex",
                # Canvas opens addresses on this host (and port) with this
                # tool.
                "domain": urlsplit(tool_url()).netloc,
                "privacy_level": "anonymous",
                "settings": {"placements": []},
            }
        ],
        "custom_fields": {},
    }


# ─── 1. Login ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Login:
    """What the login page needs to hand the browser over to the platform."""

    registration: LtiRegistration
    authorize_url: str
    signed_state: str
    # Frame that keeps the state for us, "" when the platform offers none.
    storage_target: str
    storage_key: str
    cookie_name: str
    cookie_value: str


def _storage_key(digest: str) -> str:
    return f"purplex_state_{digest[:32]}"


def _cookie_name(digest: str) -> str:
    # One cookie per login: a page may open several embeds at once.
    return f"purplex_lti_{digest[:16]}"


def begin_login(params: Mapping[str, str]) -> Login:
    """Answer a platform's login request (OIDC third-party initiated login).

    Nothing in ``params`` is signed, so none of it is trusted: it only picks
    a registration, and whatever address it names is ignored.

    Raises:
        LtiNotFound: LTI embeds are off.
        InvalidLtiLaunch: No active registration has this issuer and client.
    """
    if not enabled():
        raise LtiNotFound("Not found")
    issuer, client_id = params.get("iss", ""), params.get("client_id", "")
    registration = (
        LtiRepository.find_registration(issuer, client_id)
        if "\x00" not in issuer + client_id
        else None
    )
    if registration is None:
        # Not secret, and what an administrator needs to see when a new
        # platform does not work; %r keeps a crafted value on one line.
        logger.warning(
            "LTI login refused: no active registration for iss=%r client_id=%r",
            issuer[:255],
            client_id[:255],
        )
        raise InvalidLtiLaunch("This course site is not registered with Purplex.")
    login_hint = params.get("login_hint", "")
    message_hint = params.get("lti_message_hint", "")
    if not login_hint or len(login_hint) + len(message_hint) > _MAX_HINT_CHARS:
        raise _refuse_launch("login_hint", registration)

    storage_target = params.get("lti_storage_target", "")
    if not _STORAGE_TARGET_RE.match(storage_target):
        storage_target = ""
    signed_state, nonce = lti_oidc.mint_state(registration.id, storage_target)
    digest = lti_oidc.state_digest(signed_state)
    query = {
        "scope": "openid",
        "response_type": "id_token",
        "response_mode": "form_post",
        "prompt": "none",
        "client_id": registration.client_id,
        "redirect_uri": tool_url(LAUNCH_PATH),
        "login_hint": login_hint,
        "state": signed_state,
        "nonce": nonce,
    }
    if message_hint:
        query["lti_message_hint"] = message_hint
    parts = urlsplit(registration.auth_login_url)
    merged = urlencode([*parse_qsl(parts.query), *query.items()])
    return Login(
        registration=registration,
        authorize_url=urlunsplit(parts._replace(query=merged, fragment="")),
        signed_state=signed_state,
        storage_target=storage_target,
        storage_key=_storage_key(digest),
        cookie_name=_cookie_name(digest),
        cookie_value=digest,
    )


# ─── 2. Launch ─────────────────────────────────────────────────────────────


def _hash_code(launch_code: str) -> str:
    # surrogatepass: any text a request can carry has a hash.
    return hashlib.sha256(launch_code.encode("utf-8", "surrogatepass")).hexdigest()


def _target_of(uri: str) -> tuple[str, str]:
    """``(public_id, query)`` of an embed address of this tool.

    Raises:
        LaunchError: Any other address.
    """
    try:
        parts = urlsplit(uri)
        same_origin = origin_of(uri) == origin_of(tool_url())
    except ValueError as error:
        raise LaunchError("target") from error
    match = _EMBED_PATH_RE.match(parts.path)
    if not same_origin or match is None:
        raise LaunchError("target")
    options = [(k, v) for k, v in parse_qsl(parts.query) if k in _EMBED_OPTIONS]
    return match.group(1), urlencode(options)


def complete_launch(signed_state: Any, id_token: Any, platform_error: str = "") -> str:
    """Record a verified launch and return where the browser goes next.

    That address ends in ``#lti=<one-time code>``: a fragment is never sent
    to a server or put in a Referer header.

    Args:
        signed_state: The ``state`` the platform returned.
        id_token: The platform's id_token.
        platform_error: The OAuth ``error`` a platform sends in place of an
            id_token (``login_required``, say); only logged.

    Raises:
        LtiNotFound: LTI embeds are off, or the launch is for no active embed
            of this registration.
        InvalidLtiLaunch: Anything wrong with the launch.
    """
    if not enabled():
        raise LtiNotFound("Not found")
    try:
        state = lti_oidc.read_state(signed_state)
    except LaunchError as error:
        known = error.registration_id
        raise _refuse_launch(
            error.reason,
            LtiRepository.get_active_registration(known) if known else None,
        ) from error
    registration = LtiRepository.get_active_registration(state.registration_id)
    if registration is None:
        raise _refuse_launch("registration")
    if platform_error and not id_token:
        logger.warning(
            "LTI platform refused a launch: registration=%s error=%r",
            registration.id,
            platform_error[:64],
        )
        raise _refuse_launch("platform_error", registration)

    try:
        claims = lti_oidc.verify_id_token(registration, id_token, state.nonce)
        deployment = LtiRepository.get_active_deployment(
            registration, claims.deployment_id
        )
        if deployment is None:
            raise LaunchError("deployment")
        public_id, query = _target_of(claims.target_link_uri)
    except LaunchError as error:
        raise _refuse_launch(error.reason, registration) from error

    embed = EmbedRepository.get_active_by_public_id(public_id)
    if (
        embed is None
        or embed.mode != EmbedMode.LTI
        or embed.lti_registration_id != registration.id
        or embed.problem_set is None
    ):
        logger.info("LTI launch refused: registration=%s reason=embed", registration.id)
        raise LtiNotFound("Embed not found", registration)

    digest = lti_oidc.state_digest(signed_state)
    launch_code = secrets.token_urlsafe(32)
    try:
        with transaction.atomic():
            account, created = LtiRepository.get_or_create_account(
                registration, claims.sub
            )
            if not account.user.is_active:
                raise _refuse_launch("account_inactive", registration)
            launch = LtiRepository.record_launch(
                account=account,
                resource_link=LtiRepository.upsert_resource_link(
                    deployment, claims.resource_link_id, embed=embed
                ),
                embed=embed,
                nonce=state.nonce,
                roles=claims.roles,
                lineitem_url=claims.lineitem_url,
                scopes=claims.ags_scopes,
                platform_family=claims.platform_family,
                code_hash=_hash_code(launch_code),
                state_hash=digest,
                issued_at=claims.issued_at,
            )
            LtiRepository.update_account_details(account, claims.name, claims.email)
    except NonceAlreadyUsed as error:
        raise _refuse_launch("replay", registration) from error

    logger.info(
        "LTI launch verified: embed=%s user=%s launch=%s new_account=%s "
        "learner=%s storage=%s",
        embed.public_id,
        account.user_id,
        launch.id,
        created,
        launch.is_learner,
        bool(state.storage_target),
    )
    fragment = {"lti": launch_code}
    if state.storage_target:
        fragment |= {"target": state.storage_target, "key": _storage_key(digest)}
    return (
        f"/embed/{embed.public_id}/{'?' if query else ''}{query}#{urlencode(fragment)}"
    )


# ─── 3. Session ────────────────────────────────────────────────────────────


def _proof_of_login(
    launch, signed_state: Any, cookies: Mapping[str, str]
) -> str | None:
    """How this browser shows that it started the login of ``launch``:
    "storage" or "cookie", or None when it does not."""
    expected = launch.state_hash
    if isinstance(signed_state, str) and hmac.compare_digest(
        lti_oidc.state_digest(signed_state), expected
    ):
        return "storage"
    cookie = cookies.get(_cookie_name(expected), "")
    if hmac.compare_digest(cookie.encode(), expected.encode()):
        return "cookie"
    return None


def start_session(
    embed,
    launch_code: Any,
    signed_state: Any,
    cookies: Mapping[str, str],
    language: Any = None,
) -> dict[str, Any]:
    """An identified session for the visitor a launch names.

    Args:
        embed: The active LTI-mode embed the page belongs to.
        launch_code: The one-time code from the page's address. It is used up
            whatever comes of this call.
        signed_state: The state the page read back from the platform's
            storage, if it did.
        cookies: The request's cookies, for the one set at login.
        language: The page's interface language (``?lang=``); as for a
            PrairieLearn student it only seeds a new account's
            ``language_preference``.

    Returns:
        See ``identified_service.session_for``.

    Raises:
        LtiNotFound: LTI embeds are off, or the embed has no active
            registration or no problem set.
        InvalidLtiLaunch: The code is unknown, used, expired or for another
            embed, or this browser did not start the login.
        EmbedLanguageRejected: ``language`` is not in EMBED_LANGUAGES.
    """
    from .session_service import embed_language

    registration = embed.lti_registration
    if (
        not enabled()
        or registration is None
        or not registration.active
        or embed.problem_set is None
    ):
        raise LtiNotFound("Embed not found")
    visitor_language = embed_language(language)

    launch = (
        LtiRepository.use_code(
            _hash_code(launch_code),
            timezone.now() - timedelta(seconds=CODE_TTL_SECONDS),
        )
        if isinstance(launch_code, str) and launch_code
        else None
    )
    if launch is None or launch.embed_id != embed.id:
        raise _refuse_launch("code", registration)
    proof = _proof_of_login(launch, signed_state, cookies)
    if proof is None:
        raise _refuse_launch("browser", registration)
    if not launch.account.user.is_active:
        raise _refuse_launch("account_inactive", registration)

    user_id = launch.account.user_id
    if LtiRepository.is_first_session(launch):
        UserRepository.set_language_preference(user_id, visitor_language)
    logger.info(
        "LTI session started: embed=%s user=%s launch=%s proof=%s",
        embed.public_id,
        user_id,
        launch.id,
        proof,
    )
    return identified_service.session_for(user_id, embed, launch.id)


def launch_is_valid(launch_id: int, embed, user_id: int) -> bool:
    """Whether a visitor token's launch still stands: LTI is on, and the
    registration, the deployment and the embed are still the launch's."""
    registration = embed.lti_registration
    if not enabled() or registration is None or not registration.active:
        return False
    launch = LtiRepository.get_launch(launch_id, user_id)
    return (
        launch is not None
        and launch.embed_id == embed.id
        and launch.resource_link.deployment.active
        and launch.resource_link.deployment.registration_id == registration.id
    )


# ─── Submissions ───────────────────────────────────────────────────────────


def record_submission(scope, submission) -> None:
    """Record the launch a visitor's new submission was made in, before the
    work is graded (``session_service.record_submission``)."""
    LtiRepository.record_submission(scope.launch_id, submission)


def last_submission(user, scope, *, may_run: bool = True) -> dict[str, Any] | None:
    """The visitor's newest graded submission to this link, with its result
    (``identified_service.result_shown_again``), or None.

    Raises:
        VisitorRefused: The launch is gone.
    """
    launch = LtiRepository.get_launch(scope.launch_id, user.id)
    if launch is None:
        raise identified_service.VisitorRefused("This launch is no longer valid")
    return identified_service.result_shown_again(
        LtiRepository.get_latest_completed_submission(launch), may_run=may_run
    )
