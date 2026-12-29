"""Grades of LTI embeds: what is sent to the course site, and when.

What is sent is the best score the person was shown for work done in launches
of the same gradebook column. It never goes down, and nothing else counts: no
attempt, retry or late submission costs anything.

Each grade is an ``LtiGrade`` row that says whether it is to be sent:

1. ``queue_grade_best_effort``: grading a submission marks the row, in the
   transaction that stores the result, and asks for a send when it commits.
2. ``send_grade`` (the ``post_lti_grade`` task) claims the row, works out the
   score from the submissions, posts it and writes down what came of it. The
   request is made between two short transactions, so nobody waits for the
   platform: neither a student who submits again nor another worker.
3. ``send_due_grades`` (a beat task) sends rows whose time has come: those a
   platform refused for now, and those whose task was lost.

Nothing here can fail a submission.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

from purplex.embed.models import EmbedMode, LtiGrade, LtiGradeStatus
from purplex.embed.repositories import LtiRepository
from purplex.problems_app.handlers.result_visibility import submission_outcome_shown

from . import lti_ags, lti_http
from .identified_service import VisitorRefused
from .lti_service import enabled

logger = logging.getLogger(__name__)

# Longer than sending can take: at most four requests (a token, the score, and
# both again), each with the timeouts of ``lti_http``.
CLAIM_FOR = timedelta(minutes=2)

# Minutes until a refused grade is tried again; the last value repeats. With
# MAX_ATTEMPTS that is about a week: a platform that is down, or whose
# administrator switched Purplex off by mistake, has that long to come back.
RETRY_AFTER_MINUTES = (1, 5, 15, 60, 180, 360, 720)
MAX_ATTEMPTS = 20

# How many due grades one beat run hands out.
SWEEP_LIMIT = 200


# ─── Marking a grade to be sent ────────────────────────────────────────────


def queue_grade_best_effort(submission) -> None:
    """Have the grade ``submission`` counts for sent once it is committed.

    Does nothing for a submission made outside an LTI launch, as anyone but a
    learner, or in a launch that names no gradebook column. Never raises and
    never spoils the caller's transaction.
    """
    if not enabled():
        return
    try:
        # A savepoint: a database error here must not undo the grading.
        with transaction.atomic():
            launch = LtiRepository.get_launch_of_submission(submission.pk)
            if launch is None or not launch.is_graded:
                return
            grade = LtiRepository.mark_grade_due(launch.account_id, launch.lineitem_url)
        _send_after_commit(grade.id)
    except Exception:
        logger.exception("LTI grade not queued: submission=%s", submission.pk)


def resend(grade_ids: list[int]) -> None:
    """Send these grades now, also those the platform has already."""
    LtiRepository.mark_grades_for_resending(grade_ids)
    for grade_id in grade_ids:
        _send_after_commit(grade_id)


def send_due_grades() -> int:
    """Hand out the grades that are due; returns how many."""
    if not enabled():
        return 0
    grade_ids = LtiRepository.get_due_grade_ids(SWEEP_LIMIT)
    for grade_id in grade_ids:
        _send_after_commit(grade_id)
    return len(grade_ids)


def _send_after_commit(grade_id: int) -> None:
    from purplex.embed.tasks import post_lti_grade

    # robust: with the broker down the submission is still answered, and
    # send_due_grades finds the row.
    transaction.on_commit(lambda: post_lti_grade.delay(grade_id), robust=True)


# ─── Sending ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Failure:
    reason: str
    # Trying again would not help.
    final: bool = False


def send_grade(grade_id: int) -> None:
    """Send a grade if it is due and nobody else is sending it."""
    # Again when a better score came in meanwhile.
    while enabled():
        grade = LtiRepository.claim_grade(grade_id, CLAIM_FOR)
        if grade is None:
            return
        work = LtiRepository.get_graded_work(grade.account_id, grade.lineitem_url)
        score = _best_score(grade, work)
        if score is None:
            failure = _Failure("There is no graded work for this column", final=True)
        elif grade.posted_at is not None and score == grade.posted_score:
            failure = None
        else:
            failure = _post(grade, work, score)
        _settle(grade, score, failure)


def _best_score(grade: LtiGrade, work: list) -> int | None:
    """The best score the person was shown, never less than what the platform
    has; None without any."""
    scores = [submission_outcome_shown(made.submission)["score"] for made in work]
    if grade.posted_score is not None:
        scores.append(grade.posted_score)
    return max(0, min(lti_ags.SCORE_MAXIMUM, max(scores))) if scores else None


def _post(grade: LtiGrade, work: list, score: int) -> _Failure | None:
    """Post one score; what went wrong, or None."""
    registration = grade.account.registration
    first_time = grade.posted_score is None
    try:
        lti_ags.post_score(
            registration,
            grade.lineitem_url,
            lti_ags.Score(
                user_id=grade.account.sub,
                given=score,
                timestamp=grade.score_timestamp,
                first_submitted_at=(
                    work[0].submission.submitted_at if first_time else None
                ),
                platform_family=work[-1].launch.platform_family if work else "",
            ),
        )
    except lti_ags.ScoreRefused as refusal:
        passing = (
            refusal.is_throttled
            or refusal.status in (401, 408)
            or refusal.status >= 500
        )
        failure = _Failure(str(refusal), final=not passing)
    except lti_ags.TokenRefused as refusal:
        failure = _Failure(str(refusal))
    except lti_http.PlatformUnavailable as error:
        failure = _Failure(f"No usable answer: {error}")
    except lti_http.PlatformAddressRefused:
        failure = _Failure(
            "The column or the token address is not on an origin of the "
            "registration, or not https",
            final=True,
        )
    except ImproperlyConfigured as error:
        failure = _Failure(str(error))
    except Exception:
        # A bug, or the cache is down: later is better than never.
        logger.exception("LTI grade not sent: grade=%s", grade.id)
        failure = _Failure("Internal error, see the log")
    else:
        failure = None
    # Never what the platform said: it can be about the person.
    logger.log(
        logging.INFO if failure is None else logging.WARNING,
        "LTI grade %s: grade=%s registration=%s score=%s",
        "sent" if failure is None else "not sent",
        grade.id,
        registration.id,
        score,
    )
    return failure


def _settle(claimed: LtiGrade, score: int | None, failure: _Failure | None) -> None:
    """Write down what came of sending ``score`` and give up the claim."""
    with transaction.atomic():
        grade = LtiRepository.lock_grade(claimed.id)
        if grade is None or grade.score_timestamp != claimed.score_timestamp:
            # The account was deleted meanwhile, or this took so long that
            # somebody else claimed the grade: theirs is the later word.
            return
        now = timezone.now()
        grade.last_error = failure.reason if failure else ""
        if failure is None:
            if grade.posted_at is None or grade.posted_score != score:
                grade.posted_score = score
                grade.posted_at = now
            grade.attempts = 0
            # With the row locked no more work can be added without marking it
            # again, so nothing is missed between this look and the next claim.
            work = LtiRepository.get_graded_work(grade.account_id, grade.lineitem_url)
            better = _best_score(grade, work) != score
            grade.status = LtiGradeStatus.PENDING if better else LtiGradeStatus.SENT
            grade.next_attempt_at = now if better else None
        else:
            grade.attempts += 1
            if failure.final or grade.attempts >= MAX_ATTEMPTS:
                grade.status = LtiGradeStatus.FAILED
                grade.next_attempt_at = None
            else:
                step = min(grade.attempts, len(RETRY_AFTER_MINUTES)) - 1
                grade.status = LtiGradeStatus.RETRY
                grade.next_attempt_at = now + timedelta(
                    minutes=RETRY_AFTER_MINUTES[step]
                )
        LtiRepository.release_grade(grade)


# ─── What the visitor is told ──────────────────────────────────────────────

_STATE_OF = {
    LtiGradeStatus.PENDING: "sending",
    LtiGradeStatus.SENT: "sent",
    LtiGradeStatus.RETRY: "retrying",
    LtiGradeStatus.FAILED: "failed",
}


def grade_status(user, scope) -> dict[str, Any]:
    """Where the visitor's grade is.

    Returns:
        ``{"state", "score"}``. ``state``: ``preview`` (not a learner: nothing
        is sent), ``unavailable`` (the launch has no gradebook column Purplex
        may write to), ``none`` (nothing graded yet), ``sending``, ``sent``,
        ``retrying`` or ``failed``. ``score``: what the course site has
        (0-100), or None.

    Raises:
        VisitorRefused: Not an LTI visitor, or the launch is gone.
    """
    if scope.mode != EmbedMode.LTI or scope.launch_id is None:
        raise VisitorRefused("Grades are only sent for visitors from a course site")
    launch = LtiRepository.get_launch(scope.launch_id, user.id)
    if launch is None:
        raise VisitorRefused("This launch is no longer valid")
    if not launch.is_learner:
        return {"state": "preview", "score": None}
    if not launch.accepts_scores:
        return {"state": "unavailable", "score": None}
    grade = LtiRepository.get_grade(launch.account_id, launch.lineitem_url)
    if grade is None:
        return {"state": "none", "score": None}
    return {"state": _STATE_OF[grade.status], "score": grade.posted_score}
