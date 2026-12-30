"""Embed visitor sessions: mint a throwaway demo user and its token, and
turn a token back into (user, scope).

No Django session is created; the visitor's only credential is the token.
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.core.validators import slug_re

from purplex.embed.models import ANONYMOUS_MODES, EmbedMode
from purplex.embed.repositories import EmbedRepository, PrairieLearnRepository
from purplex.problems_app.repositories import ProblemRepository
from purplex.problems_app.services.demo_queue_service import demo_queue_is_healthy
from purplex.problems_app.services.student_service import StudentService
from purplex.users_app.repositories import UserRepository
from purplex.utils.error_codes import ErrorCode

from . import demo_limits, identified_service, token_service
from .demo_limits import DemoUnavailable, EmbedRefusal
from .token_service import InvalidEmbedToken

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmbedScope:
    """What an embed token may act on; ``request.auth`` for embed requests."""

    public_id: str
    mode: str
    problem_id: int
    problem_slug: str
    # Where the visitor's submissions are recorded (never chosen by them).
    problem_set_slug: str
    user_id: int
    # The verified launch of an identified (PrairieLearn, LTI) visitor, else
    # None.
    launch_id: int | None = None

    @property
    def anonymous(self) -> bool:
        """A demo or SPLICE visitor: demo caps, queue and limits apply."""
        return self.mode in ANONYMOUS_MODES


class EmbedNotFound(EmbedRefusal):
    status = 404
    code = ErrorCode.NOT_FOUND


# Languages an embed visitor may choose (``?lang=`` on the embed page, sent
# as ``language`` when the session starts): the visitor's
# ``language_preference``, so AI feedback comes back in that language. Keep in
# step with EMBED_LOCALES in purplex/client/src/embed/embedLanguage.ts.
EMBED_LANGUAGES = ("en", "es", "hi", "te", "zh", "mi")
DEFAULT_EMBED_LANGUAGE = "en"


class EmbedLanguageRejected(EmbedRefusal):
    status = 400
    code = ErrorCode.VALIDATION_ERROR


def embed_language(value: Any) -> str:
    """The visitor language for a session request's ``language`` field.

    Absent (None or "") gives DEFAULT_EMBED_LANGUAGE.

    Raises:
        EmbedLanguageRejected: Anything else that is not in EMBED_LANGUAGES.
    """
    if value is None or value == "":
        return DEFAULT_EMBED_LANGUAGE
    if not isinstance(value, str) or value not in EMBED_LANGUAGES:
        raise EmbedLanguageRejected(
            f"Unsupported language. Use one of: {', '.join(EMBED_LANGUAGES)}"
        )
    return value


class EmbedInputRejected(EmbedRefusal):
    status = 400
    code = ErrorCode.EMBED_SCOPE


class EmbedInputTooLarge(EmbedRefusal):
    status = 413
    code = ErrorCode.INPUT_TOO_LARGE


def is_embed_account(user) -> bool:
    """Whether ``user`` is an embed visitor rather than a Firebase account."""
    from purplex.users_app.models import AccountKind

    profile = getattr(user, "profile", None)
    kind = getattr(profile, "account_kind", AccountKind.FIREBASE)
    return kind != AccountKind.FIREBASE


def is_anonymous_account(user) -> bool:
    """Whether ``user`` is an anonymous (demo or SPLICE) embed visitor."""
    from purplex.users_app.models import AccountKind

    profile = getattr(user, "profile", None)
    return getattr(profile, "account_kind", None) == AccountKind.DEMO


def _identified_service_of(mode: str):
    """The service behind an identified mode's launches and submissions."""
    from . import lti_service, prairielearn_service

    return {EmbedMode.PL: prairielearn_service, EmbedMode.LTI: lti_service}[mode]


def _active_embed(public_id: Any):
    """The active embed with this id, as a request gives it, or None."""
    if not isinstance(public_id, str) or not slug_re.match(public_id):
        return None
    return EmbedRepository.get_active_by_public_id(public_id)


def start_session(
    public_id: Any,
    launch: Any,
    client_ip: str,
    language: Any = None,
    state: Any = None,
    cookies: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Start a visit of embed ``public_id``: an identified session from a
    launch for a PrairieLearn or LTI embed, else an anonymous demo session.

    ``launch`` is the signed launch token of a PrairieLearn embed or the
    one-time code of an LTI launch; ``state`` and the request's ``cookies`` go
    with the latter.

    Raises:
        EmbedRefusal: See ``start_demo_session``,
            ``prairielearn_service.start_session`` and
            ``lti_service.start_session``.
    """
    from . import lti_service, prairielearn_service

    embed = _active_embed(public_id)
    if embed is not None and embed.mode == EmbedMode.PL:
        return prairielearn_service.start_session(embed, launch, language)
    if embed is not None and embed.mode == EmbedMode.LTI:
        return lti_service.start_session(embed, launch, state, cookies or {}, language)
    return start_demo_session(public_id, client_ip, language)


def start_demo_session(
    public_id: Any, client_ip: str, language: Any = None
) -> dict[str, Any]:
    """Create a throwaway demo user for a visitor of embed ``public_id``.

    Demo and SPLICE embeds alike (``ANONYMOUS_MODES``): a SPLICE visitor is
    an anonymous demo visitor (``account_kind="demo"``). The visitor's
    ``language_preference`` is ``language`` (see ``embed_language``).

    Returns:
        ``{"token", "expires_in", "problem_slug"}``.

    Raises:
        EmbedLanguageRejected: ``language`` is not in EMBED_LANGUAGES.
        EmbedNotFound: No active demo or SPLICE embed has this id.
        DemoUnavailable: The demo queue is backed up or Redis is down.
        DemoLimitReached: Too many sessions from this IP this hour.
    """
    visitor_language = embed_language(language)
    embed = _active_embed(public_id)
    if embed is None or embed.mode not in ANONYMOUS_MODES:
        raise EmbedNotFound("Embed not found")
    if embed.problem_set is None:
        logger.error("Embed %s has no problem set", embed.public_id)
        raise EmbedNotFound("Embed not found")
    if not demo_queue_is_healthy():
        raise DemoUnavailable(
            "The demo is busy right now. Please try again in a few minutes."
        )
    demo_limits.count_session(client_ip)

    user = UserRepository.create_demo_user(language=visitor_language)
    token = token_service.mint(
        user.id,
        embed.public_id,
        {"problem": embed.problem.slug, "mode": embed.mode},
    )
    logger.info("Demo session started: embed=%s user=%s", embed.public_id, user.id)
    return {
        "token": token,
        "expires_in": settings.EMBED_TOKEN_TTL_SECONDS,
        "problem_slug": embed.problem.slug,
    }


def authenticate(token: str) -> tuple[Any, EmbedScope]:
    """The visitor and scope a token stands for.

    Raises:
        InvalidEmbedToken: Bad signature, expired, embed inactive or no longer
            of that mode and problem, the user deleted or not an embed account
            of that kind, or (PrairieLearn, LTI) the launch no longer valid:
            its integration and key, or its registration and deployment, are
            inactive or no longer the embed's, or the mode is switched off.
    """
    from purplex.users_app.models import AccountKind

    claims = token_service.decode(token)
    embed = EmbedRepository.get_active_by_public_id(claims["embed"])
    if embed is None or embed.problem_set is None:
        raise InvalidEmbedToken("Embed inactive or unknown")
    # A demo token stays valid when the embed switches between demo and
    # SPLICE (both anonymous), never to or from any other mode.
    token_mode = claims["scope"].get("mode")
    if token_mode != embed.mode and not {token_mode, embed.mode} <= ANONYMOUS_MODES:
        raise InvalidEmbedToken("Embed changed mode")
    if embed.problem.slug != claims["scope"]["problem"]:
        raise InvalidEmbedToken("Embed now points at another problem")
    user = UserRepository.get_with_profile(int(claims["sub"]))
    if user is None or not user.is_active:
        raise InvalidEmbedToken("Visitor account gone")

    account_kinds = {EmbedMode.PL: AccountKind.PL, EmbedMode.LTI: AccountKind.LTI}
    kind = account_kinds.get(embed.mode, AccountKind.DEMO)
    if getattr(getattr(user, "profile", None), "account_kind", None) != kind:
        raise InvalidEmbedToken("Visitor account gone")
    launch_id = (
        None if embed.mode in ANONYMOUS_MODES else _launch_of(claims, embed, user)
    )
    return user, EmbedScope(
        public_id=embed.public_id,
        mode=embed.mode,
        problem_id=embed.problem_id,
        problem_slug=embed.problem.slug,
        problem_set_slug=embed.problem_set.slug,
        user_id=user.id,
        launch_id=launch_id,
    )


def _launch_of(claims: dict[str, Any], embed, user) -> int:
    """The launch id of an identified visitor's token that is still valid."""
    from . import lti_service

    launch_id = claims["scope"].get("launch")
    if not isinstance(launch_id, int) or isinstance(launch_id, bool):
        raise InvalidEmbedToken("Malformed claims")
    if embed.mode == EmbedMode.PL:
        _check_pl_launch(launch_id, embed, user)
    elif not lti_service.launch_is_valid(launch_id, embed, user.id):
        raise InvalidEmbedToken("Launch no longer valid")
    return launch_id


def _check_pl_launch(launch_id: int, embed, user) -> None:
    integration = embed.pl_integration
    if (
        not settings.PRAIRIELEARN_EMBED_ENABLED
        or integration is None
        or not integration.active
    ):
        raise InvalidEmbedToken("PrairieLearn embeds are off")
    launch = PrairieLearnRepository.get_launch(launch_id, user.id)
    if (
        launch is None
        or launch.embed_id != embed.id
        or not launch.key.active
        or launch.key.integration_id != integration.id
    ):
        raise InvalidEmbedToken("Launch no longer valid")


def embed_scope_of(request) -> EmbedScope | None:
    """``request.auth`` when the request came with an embed token."""
    auth = getattr(request, "auth", None)
    return auth if isinstance(auth, EmbedScope) else None


def embed_problem(scope: EmbedScope, user=None) -> dict[str, Any] | None:
    """The embed's problem as the student problem-set view sends it.

    Taken from the embed's problem set, so it carries the handler configs
    the problem components need and the same redactions students get
    (``StudentService.withhold_hidden_fields``).
    None when the problem is inactive or no longer in that problem set.
    """
    problem_set = ProblemRepository.get_problem_set_by_slug(scope.problem_set_slug)
    if problem_set is None:
        return None
    for problem in StudentService.get_problem_set_problems(problem_set, user):
        if problem["slug"] == scope.problem_slug:
            return problem
    return None


# Submission fields that name a course or problem set. A visitor sets
# neither: there is no course, and the problem set is the embed's.
_CONTEXT_FIELDS = ("problem_set_slug", "course_id")


def check_submission_request(scope: EmbedScope, data: Any) -> None:
    """Refuse a submit body that leaves the token's scope or is too large.

    Raises:
        EmbedInputRejected: Another problem, or a course/problem set given.
        EmbedInputTooLarge: The answer exceeds DEMO_MAX_INPUT_BYTES (demo and
            SPLICE visitors only; an identified visitor has the normal
            limits).
    """
    if not hasattr(data, "get"):
        raise EmbedInputRejected("Invalid submission")
    if data.get("problem_slug") != scope.problem_slug:
        raise EmbedInputRejected("This embed cannot submit to that problem")
    for field in _CONTEXT_FIELDS:
        if data.get(field) not in (None, ""):
            raise EmbedInputRejected(f"{field} is not allowed in an embed")
    if not scope.anonymous:
        return
    raw_input = data.get("raw_input", data.get("user_prompt", ""))
    if len(str(raw_input).encode("utf-8")) > settings.DEMO_MAX_INPUT_BYTES:
        raise EmbedInputTooLarge(
            f"Answers are limited to {settings.DEMO_MAX_INPUT_BYTES} bytes in the demo"
        )


def record_submission(scope: EmbedScope, submission) -> None:
    """Note what an embed visitor's new submission belongs to.

    An identified visitor's submission is tied to the launch it was made in:
    that says which PrairieLearn question or LTI link it counts for. Nothing
    is recorded for anonymous visitors.
    """
    if scope.anonymous:
        return
    _identified_service_of(scope.mode).record_submission(scope, submission)


def last_submission(
    user, scope: EmbedScope, *, may_run: bool = True
) -> dict[str, Any] | None:
    """An identified visitor's newest graded submission to what they opened,
    with its result (``identified_service.result_shown_again``), or None.

    Raises:
        EmbedRefusal: An anonymous visitor, or the launch is gone.
    """
    if scope.anonymous:
        raise identified_service.VisitorRefused("Only for identified embed visitors")
    return _identified_service_of(scope.mode).last_submission(
        user, scope, may_run=may_run
    )


def reserve_submission(scope: EmbedScope, client_ip: str) -> None:
    """Admit one demo submission: the queue is healthy and no cap is hit.

    Counts it (per visitor, per IP, daily) before the submission row exists.

    Raises:
        DemoUnavailable: The demo queue is backed up or Redis is down.
        DemoLimitReached: A cap is exceeded.
    """
    if not demo_queue_is_healthy():
        raise DemoUnavailable(
            "The demo is busy right now. Please try again in a few minutes."
        )
    demo_limits.count_submission(scope.user_id, client_ip)
