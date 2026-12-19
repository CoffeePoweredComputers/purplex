"""Caps on anonymous demo usage, counted in Redis (rate-limit client, db 2).

Every counter is bumped with INCR (atomic, so concurrent requests can never
undercount) together with its EXPIRE in one MULTI transaction, then compared
with its cap. A refused request still counts, which can only overcount.

Fail closed: if Redis cannot be reached the demo is refused (503) rather than
run uncounted. These caps apply to demo visitors only; nothing here runs for
normal users.
"""

import logging
from datetime import UTC, datetime

import redis
from django.conf import settings

from purplex.utils.error_codes import ErrorCode
from purplex.utils.redis_client import get_rate_limit_client

logger = logging.getLogger(__name__)

DAY_SECONDS = 24 * 60 * 60
HOUR_SECONDS = 60 * 60


class EmbedRefusal(Exception):
    """A demo request that must be refused with ``status`` and ``code``."""

    status = 400
    code = ErrorCode.VALIDATION_ERROR

    def __init__(self, message: str, **extra):
        super().__init__(message)
        self.message = message
        self.extra = extra


class DemoLimitReached(EmbedRefusal):
    """A cap was hit. The embed shows "Demo limit reached for today"."""

    status = 429
    code = ErrorCode.DEMO_LIMIT_REACHED


class DemoUnavailable(EmbedRefusal):
    """The demo cannot take work now (Redis down, demo queue backed up)."""

    status = 503
    code = ErrorCode.DEMO_UNAVAILABLE


def _today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _hour() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H")


def _count(keys: list[tuple[str, int]]) -> list[int]:
    """INCR each key (setting its TTL) atomically; return the new values.

    Raises:
        DemoUnavailable: Redis cannot be reached.
    """
    try:
        pipe = get_rate_limit_client().pipeline(transaction=True)
        for key, ttl in keys:
            pipe.incr(key)
            pipe.expire(key, ttl)
        results = pipe.execute()
    except redis.RedisError as error:
        logger.error("Demo caps unavailable, refusing demo request: %s", error)
        raise DemoUnavailable(
            "The demo is unavailable right now. Please try again later."
        ) from error
    return [int(value) for value in results[0::2]]


def _refuse_if_over(counts: list[int], caps: list[tuple[int, str]]) -> None:
    for count, (cap, limit) in zip(counts, caps, strict=True):
        if count > cap:
            logger.warning("Demo cap %s reached (%d > %d)", limit, count, cap)
            raise DemoLimitReached("Demo limit reached for today.", limit=limit)


def count_session(client_ip: str) -> None:
    """Count a new visitor session from ``client_ip`` (per IP per hour).

    Raises:
        DemoLimitReached: Too many sessions from this IP this hour.
        DemoUnavailable: Redis cannot be reached.
    """
    counts = _count([(f"demo:sessions:ip:{client_ip}:{_hour()}", 2 * HOUR_SECONDS)])
    _refuse_if_over(counts, [(settings.DEMO_SESSIONS_PER_IP_PER_HOUR, "ip_sessions")])


def count_submission(user_id: int, client_ip: str) -> None:
    """Count one demo submission. Call it before the submission row exists.

    Counts per visitor, per IP per UTC day, and all demo submissions per UTC
    day (``demo:subs:<date>``, DEMO_DAILY_SUBMISSION_CAP).

    Raises:
        DemoLimitReached: Any of the three caps is exceeded.
        DemoUnavailable: Redis cannot be reached.
    """
    today = _today()
    counts = _count(
        [
            (f"demo:subs:user:{user_id}", DAY_SECONDS),
            (f"demo:subs:ip:{client_ip}:{today}", 2 * DAY_SECONDS),
            (f"demo:subs:{today}", 2 * DAY_SECONDS),
        ]
    )
    _refuse_if_over(
        counts,
        [
            (settings.DEMO_SUBMISSIONS_PER_VISITOR, "visitor_submissions"),
            (settings.DEMO_SUBMISSIONS_PER_IP_PER_DAY, "ip_submissions"),
            (settings.DEMO_DAILY_SUBMISSION_CAP, "daily_submissions"),
        ],
    )


def count_probe() -> None:
    """Count one demo probe against DEMO_DAILY_PROBE_CAP (per UTC day).

    Raises:
        DemoLimitReached: The daily probe cap is exceeded.
        DemoUnavailable: Redis cannot be reached.
    """
    counts = _count([(f"demo:probes:{_today()}", 2 * DAY_SECONDS)])
    _refuse_if_over(counts, [(settings.DEMO_DAILY_PROBE_CAP, "daily_probes")])
