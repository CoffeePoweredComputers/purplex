"""Caps on anonymous demo usage, counted in Redis (rate-limit client, db 2).

Each request checks a list of counters, narrowest first (visitor, IP, then
all demo traffic). One Lua script checks every counter against its cap and
only then INCRs them all, with their EXPIRE, atomically. A refused request
counts nothing, so a visitor or address over its own cap cannot use up the
global caps that every other visitor shares.

IPv6 addresses are counted per /64, the smallest block a client is usually
given: a client can pick any address inside it.

Fail closed: if Redis cannot be reached the demo is refused (503) rather than
run uncounted. These caps apply to demo visitors only; nothing here runs for
normal users.
"""

import ipaddress
import logging
from datetime import UTC, datetime

import redis
from django.conf import settings

from purplex.utils.error_codes import ErrorCode
from purplex.utils.redis_client import get_rate_limit_client

logger = logging.getLogger(__name__)

DAY_SECONDS = 24 * 60 * 60
HOUR_SECONDS = 60 * 60

# Every counter key starts with this (tests give each test its own prefix).
KEY_PREFIX = "demo:"

IPV6_PREFIX_LENGTH = 64

# KEYS: counters, narrowest first. ARGV: cap, ttl for each key in turn.
# Returns 0 when admitted (every counter INCRed), else the 1-based index of
# the first counter already at its cap (nothing INCRed).
_ADMIT_SCRIPT = """
for i, key in ipairs(KEYS) do
  if tonumber(redis.call('GET', key) or '0') >= tonumber(ARGV[2 * i - 1]) then
    return i
  end
end
for i, key in ipairs(KEYS) do
  redis.call('INCR', key)
  redis.call('EXPIRE', key, ARGV[2 * i])
end
return 0
"""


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


def _key(*parts: object) -> str:
    return KEY_PREFIX + ":".join(str(part) for part in parts)


def ip_bucket(client_ip: str) -> str:
    """The address the per-IP caps count: IPv6 per /64, IPv4 as is.

    A value that is not an IP address is returned unchanged.
    """
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        return client_ip
    if address.version == 6:
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        network = ipaddress.ip_network(f"{address}/{IPV6_PREFIX_LENGTH}", strict=False)
        return str(network)
    return str(address)


def _admit(counters: list[tuple[str, int, int, str]]) -> None:
    """Count one request against ``(key, cap, ttl, limit)`` counters.

    Raises:
        DemoLimitReached: A counter is at its cap; nothing was counted.
        DemoUnavailable: Redis cannot be reached.
    """
    keys = [key for key, _, _, _ in counters]
    args: list[int] = []
    for _, cap, ttl, _ in counters:
        args.extend((cap, ttl))
    try:
        refused = int(
            get_rate_limit_client().eval(_ADMIT_SCRIPT, len(keys), *keys, *args)
        )
    except redis.RedisError as error:
        logger.error("Demo caps unavailable, refusing demo request: %s", error)
        raise DemoUnavailable(
            "The demo is unavailable right now. Please try again later."
        ) from error
    if refused:
        _, cap, _, limit = counters[refused - 1]
        logger.warning("Demo cap %s reached (cap %d)", limit, cap)
        raise DemoLimitReached("Demo limit reached for today.", limit=limit)


def count_session(client_ip: str) -> None:
    """Count a new visitor session: per IP per hour, and all sessions per hour.

    Each session creates a user row, so the hourly total
    (DEMO_SESSIONS_PER_HOUR) bounds row growth whatever the client IP is.

    Raises:
        DemoLimitReached: A session cap is reached.
        DemoUnavailable: Redis cannot be reached.
    """
    hour = _hour()
    _admit(
        [
            (
                _key("sessions", "ip", ip_bucket(client_ip), hour),
                settings.DEMO_SESSIONS_PER_IP_PER_HOUR,
                2 * HOUR_SECONDS,
                "ip_sessions",
            ),
            (
                _key("sessions", hour),
                settings.DEMO_SESSIONS_PER_HOUR,
                2 * HOUR_SECONDS,
                "sessions",
            ),
        ]
    )


def count_submission(user_id: int, client_ip: str) -> None:
    """Count one demo submission. Call it before the submission row exists.

    Counts per visitor, per IP per UTC day, and all demo submissions per UTC
    day (``demo:subs:<date>``, DEMO_DAILY_SUBMISSION_CAP).

    Raises:
        DemoLimitReached: One of the three caps is reached.
        DemoUnavailable: Redis cannot be reached.
    """
    today = _today()
    _admit(
        [
            (
                _key("subs", "user", user_id),
                settings.DEMO_SUBMISSIONS_PER_VISITOR,
                DAY_SECONDS,
                "visitor_submissions",
            ),
            (
                _key("subs", "ip", ip_bucket(client_ip), today),
                settings.DEMO_SUBMISSIONS_PER_IP_PER_DAY,
                2 * DAY_SECONDS,
                "ip_submissions",
            ),
            (
                _key("subs", today),
                settings.DEMO_DAILY_SUBMISSION_CAP,
                2 * DAY_SECONDS,
                "daily_submissions",
            ),
        ]
    )


def count_probe(user_id: int, client_ip: str) -> None:
    """Count one demo probe: per visitor, per IP per UTC day, and all demo
    probes per UTC day (DEMO_DAILY_PROBE_CAP).

    Raises:
        DemoLimitReached: One of the three caps is reached.
        DemoUnavailable: Redis cannot be reached.
    """
    today = _today()
    _admit(
        [
            (
                _key("probes", "user", user_id),
                settings.DEMO_PROBES_PER_VISITOR,
                DAY_SECONDS,
                "visitor_probes",
            ),
            (
                _key("probes", "ip", ip_bucket(client_ip), today),
                settings.DEMO_PROBES_PER_IP_PER_DAY,
                2 * DAY_SECONDS,
                "ip_probes",
            ),
            (
                _key("probes", today),
                settings.DEMO_DAILY_PROBE_CAP,
                2 * DAY_SECONDS,
                "daily_probes",
            ),
        ]
    )
