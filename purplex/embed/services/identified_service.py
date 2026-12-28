"""What every identified visitor (PrairieLearn, LTI) has in common once their
launch is verified: the session token, the consent asked inside the embed,
and the last result shown again after a reload.
"""

from typing import Any

from django.conf import settings

from purplex.problems_app.handlers import get_handler, is_registered
from purplex.problems_app.repositories import ProblemRepository
from purplex.users_app.models import ConsentMethod, ConsentType
from purplex.users_app.services.consent_service import ConsentService
from purplex.utils.error_codes import ErrorCode

from . import token_service
from .demo_limits import EmbedRefusal


class VisitorRefused(EmbedRefusal):
    """The endpoint is not for this visitor, or their launch is gone."""

    status = 403
    code = ErrorCode.EMBED_SCOPE


class ConsentInvalid(EmbedRefusal):
    status = 400
    code = ErrorCode.VALIDATION_ERROR


def session_for(user_id: int, embed, launch_id: int) -> dict[str, Any]:
    """What the session endpoint answers for a verified launch.

    The token names the embed's mode and the launch;
    ``session_service.authenticate`` checks both again on every request.
    """
    scope = {"problem": embed.problem.slug, "mode": embed.mode, "launch": launch_id}
    return {
        "token": token_service.mint(user_id, embed.public_id, scope),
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
    """What the identified visitor has decided, and what the embed needs.

    ``ai_processing.required``: the problem cannot be graded without it.
    ``research_use.decided``: the visitor answered the research question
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
    """Record the identified visitor's answers on the consent screen.

    ``data`` is ``{"ai_processing": bool, "research_use": bool}``; either may
    be left out to leave it unchanged. Records are appended through
    ConsentService (method ``in_app``): a grant for True, a refusal or
    withdrawal (``granted=False``) for False. Refusing research use changes
    nothing else: the visitor keeps working. Refusing AI processing is
    recorded too; the problem then cannot be submitted if it needs AI.

    Raises:
        ConsentInvalid: Neither field given, or a value that is not a bool.
    """
    if not hasattr(data, "get"):
        raise ConsentInvalid("Invalid consent")
    choices = {
        ConsentType.AI_PROCESSING: data.get("ai_processing"),
        ConsentType.RESEARCH_USE: data.get("research_use"),
    }
    given = {kind: value for kind, value in choices.items() if value is not None}
    if not given or any(not isinstance(value, bool) for value in given.values()):
        raise ConsentInvalid("Give ai_processing and/or research_use as true/false")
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


# ─── The last submission, shown again ──────────────────────────────────────


def result_shown_again(submission, *, may_run: bool = True) -> dict[str, Any] | None:
    """A graded submission's result as its visitor got it, or None for None.

    Built by the code that built it when it was graded, so it holds nothing
    they were not shown then (locked rows and a withheld reference solution
    stay so). Only a Refute outcome that is no longer cached runs the
    problem's code, and not when ``may_run`` is false: the answer then comes
    without its outcome.
    """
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
