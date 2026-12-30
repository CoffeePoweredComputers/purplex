"""The address an instructor pastes into an assignment of their course site.

An administrator registers the course site (``LtiRegistration``) once; after
that the owner of a problem set gets the address of each of its problems
without one.
"""

from typing import Any

from django.conf import settings

from purplex.embed.repositories import EmbedRepository, LtiRepository
from purplex.problems_app.repositories import ProblemRepository
from purplex.utils.error_codes import ErrorCode

from . import lti_service
from .demo_limits import EmbedRefusal


class LtiEmbedUnavailable(EmbedRefusal):
    """LTI is off, no course site is registered, or no such problem."""

    status = 404
    code = ErrorCode.NOT_FOUND


class RegistrationNotChosen(EmbedRefusal):
    status = 400
    code = ErrorCode.VALIDATION_ERROR


class LtiEmbedSwitchedOff(EmbedRefusal):
    """An administrator made the problem's embed inactive. Making another one
    here would undo that, so an administrator has to switch it on again."""

    status = 409
    code = ErrorCode.EMBED_INACTIVE


class LtiProblemInactive(EmbedRefusal):
    """The problem is inactive: an embed of it opens for nobody."""

    status = 409
    code = ErrorCode.PROBLEM_INACTIVE


def course_sites() -> list:
    """The registrations an address can be made for; none while LTI is off."""
    if not lti_service.enabled() or not settings.LTI_TOOL_BASE_URL:
        return []
    return LtiRepository.get_active_registrations()


def _chosen(registration_id: Any):
    sites = course_sites()
    if not sites:
        raise LtiEmbedUnavailable("No course site is connected to Purplex.")
    if registration_id is None and len(sites) == 1:
        return sites[0]
    for site in sites:
        if site.id == registration_id:
            return site
    raise RegistrationNotChosen("Say which course site: give its registration.")


def get_or_create_address(
    user, problem_set, problem_slug: str, registration_id: Any = None
) -> tuple[str, bool]:
    """The address of a problem of ``problem_set`` for a course site, and
    whether its embed was created now. Asking again gives the same address.

    Args:
        user: Who asks; the caller has checked that the set is theirs.
        problem_set: The set submissions are recorded under.
        problem_slug: A problem of that set.
        registration_id: The course site; may be None when there is only one.

    Raises:
        LtiEmbedUnavailable: LTI is off, no course site is registered, or the
            set does not contain the problem.
        RegistrationNotChosen: There are several course sites and none was
            named, or the one named is not among them.
        LtiProblemInactive: The problem is inactive.
        LtiEmbedSwitchedOff: The problem's embed is inactive.
    """
    registration = _chosen(registration_id)
    problem = ProblemRepository.get_problem_by_slug(problem_slug)
    if (
        problem
        and not problem.is_active
        and ProblemRepository.problem_in_set(problem, problem_set)
    ):
        raise LtiProblemInactive("This problem is inactive.")
    found = problem and EmbedRepository.get_or_create_lti_embed(
        problem=problem,
        problem_set=problem_set,
        registration=registration,
        created_by=user,
    )
    if not found:
        raise LtiEmbedUnavailable("This problem is not in the problem set.")
    embed, created = found
    if not embed.active:
        raise LtiEmbedSwitchedOff(
            "An administrator switched this problem's address off."
        )
    return lti_service.embed_address(embed), created
