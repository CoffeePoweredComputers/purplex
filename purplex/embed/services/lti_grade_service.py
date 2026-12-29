"""Grades of LTI embeds: what is sent to the course site, and when.

What is sent is the best score the person was shown for work done in launches
of the same gradebook column. It never goes down, and nothing else counts: no
attempt, retry or late submission costs anything.

Each grade is an ``LtiGrade`` row that says whether it is to be sent:

1. ``queue_grade_best_effort``: grading a submission marks the row, in the
   transaction that stores the result, and asks for a send when it commits.
2. ``send_grades`` (the ``send_lti_grades`` task) sends the due rows of one
   platform, one after another. For each, ``send_grade`` claims the row, works
   out the score from the submissions, posts it and writes down what came of
   it. The request is made between two short transactions, so a student who
   submits again does not wait for the platform.
3. ``send_due_grades`` (a beat task) asks for a send where rows are due: those
   a platform refused for now, and those whose task was lost.

Nothing here can fail a submission, or hold others up: the worker that sends
grades also grades submissions, so a platform gets one sender at a time, and
one that does not answer is left alone for a minute (``send_grades``).
"""

import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.core.cache import cache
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

# How long a grade is taken by its sender at most. Longer than sending it can
# take: four requests (a token, the score, and both again), each with the
# timeouts of ``lti_http``.
CLAIM_FOR = timedelta(minutes=3)

# A sender starts on no further grade after SEND_FOR_SECONDS. Its task is
# stopped after SENDER_TIME_LIMIT, which is before its turn runs out: there is
# never a second sender while one hangs.
SEND_FOR_SECONDS = 30
SENDER_TIME_LIMIT = 170
_TURN_SECONDS = 180
# How long a platform in trouble is left alone.
_PAUSE_SECONDS = 60
# How many due grades a sender looks up at once.
_BATCH = 100

# Minutes until a refused grade is tried again; the last value repeats. With
# MAX_ATTEMPTS that is about a week: a platform that is down, or whose
# administrator switched Purplex off by mistake, has that long to come back.
RETRY_AFTER_MINUTES = (1, 5, 15, 60, 180, 360, 720)
MAX_ATTEMPTS = 20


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
            LtiRepository.mark_grade_due(launch.account_id, launch.lineitem_url)
        _send_after_commit(launch.account.registration_id)
    except Exception:
        logger.exception("LTI grade not queued: submission=%s", submission.pk)


def resend(grade_ids: list[int]) -> None:
    """Send these grades now, also those the platform has already, and even
    if it was in trouble a moment ago."""
    for registration_id in LtiRepository.mark_grades_for_resending(grade_ids):
        _send_after_commit(registration_id, even_if_paused=True)


def send_due_grades() -> None:
    """Ask for a send for every platform with grades that are due."""
    if not enabled():
        return
    for registration_id in LtiRepository.get_registrations_with_due_grades():
        _send_after_commit(registration_id)


def _send_after_commit(registration_id: int, *, even_if_paused: bool = False) -> None:
    from purplex.embed.tasks import send_lti_grades

    # robust: with the broker down the submission is still answered, and
    # send_due_grades finds the row.
    transaction.on_commit(
        lambda: send_lti_grades.delay(registration_id, even_if_paused=even_if_paused),
        robust=True,
    )


# ─── Sending ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Failure:
    reason: str
    # Trying again would not help.
    final: bool = False
    # It is not about this grade: the platform's other grades would fare the
    # same now.
    is_general: bool = False


def send_grades(registration_id: int, *, even_if_paused: bool = False) -> None:
    """Send the due grades of one platform, one after another.

    One sender at a time, which stops at the first general failure and then
    leaves the platform alone for a minute. So a platform that hangs holds one
    worker slot for one grade a minute, however many grades wait for it, and
    the rest of the slots go on grading submissions. This is about load only:
    that no grade is sent twice is up to ``claim_grade``.
    """
    turn, pause = f"lti:sending:{registration_id}", f"lti:paused:{registration_id}"
    if not enabled() or (cache.get(pause) and not even_if_paused):
        return
    if not cache.add(turn, True, _TURN_SECONDS):
        # The sender at work looks for more when it is done.
        return
    is_well = False
    try:
        is_well = _send_due_of(registration_id)
    finally:
        # Also when it broke off or was stopped by its time limit.
        if not is_well:
            cache.set(pause, True, _PAUSE_SECONDS)
        cache.delete(turn)
    # Marked while this one had the turn, or left over. A new task, so that
    # those that wait for a slot come first.
    if is_well and LtiRepository.get_due_grade_ids(registration_id, 1):
        _send_after_commit(registration_id)


def _send_due_of(registration_id: int) -> bool:
    """Send due grades until time is up; False when the platform is in
    trouble."""
    stop_at = time.monotonic() + SEND_FOR_SECONDS
    for grade_id in LtiRepository.get_due_grade_ids(registration_id, _BATCH):
        failure = send_grade(grade_id)
        if failure is not None and failure.is_general:
            return False
        if time.monotonic() > stop_at:
            break
    return True


def send_grade(grade_id: int) -> _Failure | None:
    """Send a grade if it is due and nobody else is sending it.

    Returns:
        What went wrong the last time it was tried, or None.
    """
    failure = None
    # Again when a better score came in meanwhile.
    while enabled() and not (failure is not None and failure.is_general):
        grade = LtiRepository.claim_grade(grade_id, CLAIM_FOR)
        if grade is None:
            break
        work = LtiRepository.get_graded_work(grade.account_id, grade.lineitem_url)
        score = _best_score(grade, work)
        if grade.attempts > MAX_ATTEMPTS:
            # Only when the last ones broke off: ``_settle`` ends the others.
            failure = _Failure("Given up: sending broke off", final=True)
        elif score is None:
            failure = _Failure("There is no graded work for this column", final=True)
        elif grade.posted_at is not None and score == grade.posted_score:
            failure = None
        else:
            failure = _post(grade, work, score)
        _settle(grade, score, failure)
    return failure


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
        # 401 with a token just given: the tool is switched off there.
        is_general = refusal.is_throttled or refusal.status == 401
        passing = (
            is_general
            or refusal.is_unpublished
            or refusal.status == 408
            or refusal.status >= 500
        )
        failure = _Failure(str(refusal), final=not passing, is_general=is_general)
    except lti_ags.TokenRefused as refusal:
        failure = _Failure(str(refusal), is_general=True)
    except lti_http.PlatformUnavailable as error:
        failure = _Failure(f"No usable answer: {error}", is_general=True)
    except lti_http.PlatformAddressRefused:
        failure = _Failure(
            "The column or the token address is not on an origin of the "
            "registration, or not https",
            final=True,
        )
    except ImproperlyConfigured as error:
        failure = _Failure(str(error), is_general=True)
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
        elif grade.next_attempt_at != claimed.next_attempt_at:
            # Marked again meanwhile, for newer work or by Resend. What became
            # of this score says nothing about that one: the mark stands.
            pass
        elif failure.final or grade.attempts >= MAX_ATTEMPTS:
            grade.status = LtiGradeStatus.FAILED
            grade.next_attempt_at = None
        else:
            step = min(grade.attempts, len(RETRY_AFTER_MINUTES)) - 1
            grade.status = LtiGradeStatus.RETRY
            grade.next_attempt_at = now + timedelta(minutes=RETRY_AFTER_MINUTES[step])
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
