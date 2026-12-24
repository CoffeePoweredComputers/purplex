"""PrairieLearn embeds: identified sessions from signed launches, the
in-embed consent of identified students, and signed score tokens.

The protocol (byte formats, keys, checks) is ``purplex/embed/pl_protocol.py``;
the threat model is in docs/integrations/PRAIRIELEARN.md.

- A session starts only from a launch token that verifies under an active key
  of the embed's own integration, names this embed, is current, and whose
  nonce was never used. Anything else gets no session (no anonymous
  fallback).
- Each PrairieLearn student (uid) of an integration has one Purplex account
  (``account_kind="pl"``), created on their first verified launch.
- Score tokens are issued only for a completed submission of the visitor on
  the embed's problem made during the current launch, signed with that
  launch's key and bound to its student, variant, question and nonce.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from django.conf import settings
from django.db import transaction

from purplex.embed import pl_protocol
from purplex.embed.models import EmbedMode
from purplex.embed.repositories import NonceAlreadyUsed, PrairieLearnRepository
from purplex.problems_app.handlers import get_handler, is_registered
from purplex.problems_app.handlers.result_visibility import submission_outcome_shown
from purplex.problems_app.repositories import ProblemRepository
from purplex.users_app.models import ConsentMethod, ConsentType
from purplex.users_app.services.consent_service import ConsentService
from purplex.utils.error_codes import ErrorCode

from . import token_service
from .demo_limits import EmbedRefusal

logger = logging.getLogger(__name__)


class InvalidLaunch(EmbedRefusal):
    """No identified session: the launch is missing, forged, expired,
    replayed or for another embed."""

    status = 403
    code = ErrorCode.INVALID_LAUNCH


class PLNotFound(EmbedRefusal):
    status = 404
    code = ErrorCode.NOT_FOUND


class PLForbidden(EmbedRefusal):
    status = 403
    code = ErrorCode.EMBED_SCOPE


class PLConsentInvalid(EmbedRefusal):
    status = 400
    code = ErrorCode.VALIDATION_ERROR


def enabled() -> bool:
    return bool(settings.DEMO_EMBED_ENABLED and settings.PRAIRIELEARN_EMBED_ENABLED)


def _refuse_launch(public_id: str, reason: str) -> InvalidLaunch:
    # ``reason`` is a fixed code (pl_protocol.TokenError.reason or one of
    # the strings below), never the token, uid or key.
    logger.info("PrairieLearn launch refused: embed=%s reason=%s", public_id, reason)
    return InvalidLaunch("This launch is not valid. Reload the page to try again.")


def start_session(embed, launch: Any, language: Any = None) -> dict[str, Any]:
    """An identified session for the student a launch names.

    Args:
        embed: The active PL-mode embed the page belongs to.
        launch: The launch token the PrairieLearn page handed the iframe.
        language: The page's interface language (``?lang=``); validated like
            a demo visitor's, and only seeds the ``language_preference`` of a
            student's new account: a returning student keeps theirs.

    Returns:
        ``{"token", "expires_in", "problem_slug", "identified": True}``.

    Raises:
        PLNotFound: PrairieLearn embeds are off, or the embed has no active
            integration or no problem set.
        InvalidLaunch: Anything wrong with the launch.
        EmbedLanguageRejected: ``language`` is not in EMBED_LANGUAGES.
    """
    from .session_service import embed_language

    integration = embed.pl_integration
    if (
        not enabled()
        or integration is None
        or not integration.active
        or embed.problem_set is None
    ):
        raise PLNotFound("Embed not found")
    visitor_language = embed_language(language)

    kid = pl_protocol.peek_kid(launch)
    key = PrairieLearnRepository.get_active_key(kid) if kid else None
    if key is None or key.integration_id != integration.id:
        raise _refuse_launch(embed.public_id, "kid")
    try:
        claims = pl_protocol.verify_launch(launch, {key.key_id: key.secret})
    except pl_protocol.TokenError as error:
        raise _refuse_launch(embed.public_id, error.reason) from error
    if claims["embed"] != embed.public_id:
        raise _refuse_launch(embed.public_id, "embed")

    try:
        with transaction.atomic():
            account, created = PrairieLearnRepository.get_or_create_account(
                integration, claims["uid"], visitor_language
            )
            if not account.user.is_active:
                raise _refuse_launch(embed.public_id, "account_inactive")
            record = PrairieLearnRepository.record_launch(
                account=account,
                embed=embed,
                key=key,
                nonce=claims["nonce"],
                variant=claims["variant"],
                question=claims["question"],
                course_instance=claims["course_instance"],
                assessment=claims["assessment"],
                issued_at=datetime.fromtimestamp(claims["iat"], tz=UTC),
            )
    except NonceAlreadyUsed as error:
        raise _refuse_launch(embed.public_id, "replay") from error

    token = token_service.mint(
        account.user_id,
        embed.public_id,
        {"problem": embed.problem.slug, "mode": EmbedMode.PL, "launch": record.id},
    )
    logger.info(
        "PrairieLearn session started: embed=%s user=%s launch=%s new_account=%s",
        embed.public_id,
        account.user_id,
        record.id,
        created,
    )
    return {
        "token": token,
        "expires_in": settings.EMBED_TOKEN_TTL_SECONDS,
        "problem_slug": embed.problem.slug,
        "identified": True,
    }


# ─── Consent ───────────────────────────────────────────────────────────────


def _ai_consent_required(scope) -> bool:
    """Whether the embed's problem sends answers to the AI service."""
    if not getattr(settings, "PRIVACY_ENABLE_AI_CONSENT_GATE", False):
        return False
    problem = ProblemRepository.get_problem_by_id(scope.problem_id)
    if problem is None or not is_registered(problem.problem_type):
        return False
    return get_handler(problem.problem_type).requires_ai_consent()


def consent_status(user, scope) -> dict[str, Any]:
    """What the identified student has decided, and what the embed needs.

    ``ai_processing.required``: the problem cannot be graded without it.
    ``research_use.decided``: the student answered the research question
    (either way) before, so the embed need not ask again.
    """
    statuses = ConsentService.get_all_consent_status(user)
    ai = statuses[ConsentType.AI_PROCESSING]
    research = statuses[ConsentType.RESEARCH_USE]
    return {
        "ai_processing": {
            "required": _ai_consent_required(scope),
            "granted": bool(ai["granted"]),
        },
        "research_use": {
            "granted": bool(research["granted"]),
            "decided": research["granted_at"] is not None,
        },
    }


def record_consent(user, scope, data: Any, client_ip: str) -> dict[str, Any]:
    """Record the identified student's answers on the consent screen.

    ``data`` is ``{"ai_processing": bool, "research_use": bool}``; either may
    be left out to leave it unchanged. Records are appended through
    ConsentService (method ``in_app``): a grant for True, a refusal or
    withdrawal (``granted=False``) for False. Refusing research use changes
    nothing else: the student keeps working. Refusing AI processing is
    recorded too; the problem then cannot be submitted if it needs AI.

    Raises:
        PLConsentInvalid: Neither field given, or a value that is not a bool.
    """
    if not hasattr(data, "get"):
        raise PLConsentInvalid("Invalid consent")
    choices = {
        ConsentType.AI_PROCESSING: data.get("ai_processing"),
        ConsentType.RESEARCH_USE: data.get("research_use"),
    }
    given = {kind: value for kind, value in choices.items() if value is not None}
    if not given or any(not isinstance(value, bool) for value in given.values()):
        raise PLConsentInvalid("Give ai_processing and/or research_use as true/false")
    for consent_type, granted in given.items():
        if granted:
            ConsentService.grant_consent(
                user=user,
                consent_type=consent_type,
                ip_address=client_ip,
                consent_method=ConsentMethod.IN_APP,
            )
        else:
            ConsentService.withdraw_consent(
                user=user, consent_type=consent_type, ip_address=client_ip
            )
    return consent_status(user, scope)


# ─── The student's last submission ─────────────────────────────────────────


def last_submission(user, scope, *, may_run: bool = True) -> dict[str, Any] | None:
    """The student's newest graded submission to this question, with its result.

    PrairieLearn reloads its page to record a score, so the embed starts over
    right after grading; it shows this again. The payload is the one the
    student got when the submission was graded, built by the same code, so it
    holds nothing they were not shown then (locked rows and a withheld
    reference solution stay so). It carries no score token. Only a Refute
    outcome that is no longer cached runs the problem's code, and not when
    ``may_run`` is false: the answer then comes without its outcome.

    Raises:
        PLForbidden: Not a PrairieLearn visitor, or the launch is gone.
    """
    if scope.mode != EmbedMode.PL or scope.launch_id is None or not enabled():
        raise PLForbidden("Only for PrairieLearn embeds")
    launch = PrairieLearnRepository.get_launch(scope.launch_id, user.id)
    if launch is None:
        raise PLForbidden("This launch is no longer valid")
    submission = PrairieLearnRepository.get_latest_completed_submission(launch)
    if submission is None or not is_registered(submission.submission_type):
        return None
    from purplex.problems_app.tasks.pipeline import build_completion_result

    handler = get_handler(submission.submission_type)
    return build_completion_result(
        submission=submission,
        handler=handler,
        user_input=submission.raw_input,
        legacy_fields=handler.rebuild_result_fields(submission, may_run=may_run),
    )


# ─── Score tokens ──────────────────────────────────────────────────────────


def record_submission(scope, submission) -> None:
    """Record the launch an identified student's new submission was made in.

    Called by the submit view right after it creates the row, before the
    work is graded. No-op for anonymous (demo, SPLICE) visitors.
    """
    if scope.mode != EmbedMode.PL or scope.launch_id is None:
        return
    PrairieLearnRepository.record_submission(scope.launch_id, submission)


def issue_score_token(user, scope, submission_id: Any) -> dict[str, Any]:
    """A score token for one graded submission of an identified student.

    Returns:
        ``{"submission_id", "score" (0..1), "score_token"}``.

    Raises:
        PLForbidden: Not a PrairieLearn visitor, or the launch or its key is
            no longer valid.
        PLNotFound: No completed submission of this visitor on this problem
            with that id, made in this launch (``record_submission``).
    """
    if scope.mode != EmbedMode.PL or scope.launch_id is None or not enabled():
        raise PLForbidden("Score tokens are only for PrairieLearn embeds")
    launch = PrairieLearnRepository.get_launch(scope.launch_id, user.id)
    if launch is None or not launch.key.active:
        raise PLForbidden("This launch is no longer valid")
    if launch.embed.public_id != scope.public_id:
        raise PLForbidden("This launch is no longer valid")
    # Only work done in this launch earns a token for this launch's variant:
    # not work done in another embed (another problem set or assessment) or
    # another variant of this one, even by the same student on the same
    # problem.
    submission = PrairieLearnRepository.get_completed_submission_of_launch(
        launch.id, str(submission_id or ""), user.id, scope.problem_id
    )
    if submission is None or submission.submitted_at < launch.created_at:
        raise PLNotFound("Submission not found")
    # The token passes through the student's browser and PrairieLearn shows its
    # score, so it is the score the student is shown here.
    shown = submission_outcome_shown(submission)["score"]
    score = max(0, min(100, int(shown)))
    token = pl_protocol.sign_score(
        launch.key.secret,
        launch.claims(),
        score=score,
        submission=str(submission.submission_id),
    )
    # Logs only the launch pk, the submission UUID and the score; never the
    # signed token or the key secret (the rule matches the word "token").
    logger.info(  # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
        "PrairieLearn score token issued: launch=%s submission=%s score=%s",
        launch.id,
        submission.submission_id,
        score,
    )
    return {
        "submission_id": str(submission.submission_id),
        "score": score / 100,
        "score_token": token,
    }
