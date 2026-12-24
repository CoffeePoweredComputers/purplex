"""What a Refute submission told the student, kept for showing it again.

The value the function returned is not stored with a submission, so showing
the outcome again would run the function again. The cache is an optimisation:
without it (Redis down, entry expired) the caller does that.
"""

import json
import logging
from typing import Any

import redis

from purplex.utils.redis_client import get_rate_limit_client

logger = logging.getLogger(__name__)

CACHE_PREFIX = "refute:outcome:"
CACHE_TTL_SECONDS = 7 * 24 * 60 * 60


def load(submission_id: Any) -> dict[str, Any] | None:
    try:
        stored = get_rate_limit_client().get(f"{CACHE_PREFIX}{submission_id}")
        return json.loads(stored) if stored else None
    except (redis.RedisError, ValueError) as e:
        logger.warning("Refute outcome cache is unreadable: %s", e)
        return None


def store(submission_id: Any, fields: dict[str, Any]) -> None:
    try:
        get_rate_limit_client().set(
            f"{CACHE_PREFIX}{submission_id}", json.dumps(fields), ex=CACHE_TTL_SECONDS
        )
    except (redis.RedisError, TypeError) as e:
        logger.warning("Refute outcome could not be cached: %s", e)
