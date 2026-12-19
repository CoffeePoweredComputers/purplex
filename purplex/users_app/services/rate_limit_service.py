"""
Rate limiting service for authentication endpoints.
Prevents brute force attacks and excessive API usage.
"""

import logging
import time

import redis

from purplex.config.environment import config
from purplex.users_app.utils.request_helpers import get_client_ip
from purplex.utils.redis_client import get_rate_limit_client

logger = logging.getLogger(__name__)


class RateLimitService:
    """
    Redis-based rate limiting for authentication endpoints.
    """

    # Default rate limits
    AUTH_ATTEMPTS_PER_MINUTE = 10
    AUTH_ATTEMPTS_PER_HOUR = 100
    SERVICE_ACCOUNT_ATTEMPTS_PER_MINUTE = 5
    SSE_TOKEN_REQUESTS_PER_MINUTE = 20

    @classmethod
    def check_service_account_rate_limit(cls, identifier: str) -> bool:
        """
        Check if service account authentication attempt is within rate limits.
        More restrictive than regular auth.

        Args:
            identifier: IP address or service identifier

        Returns:
            True if within limits, False if rate limited
        """
        if not config.rate_limit_enabled:
            return True

        try:
            redis_client = get_rate_limit_client()  # Use centralized client

            minute_key = f"service_auth_limit:{identifier}:{int(time.time() // 60)}"
            count = redis_client.incr(minute_key)
            redis_client.expire(minute_key, 60)

            if count > cls.SERVICE_ACCOUNT_ATTEMPTS_PER_MINUTE:
                logger.warning(f"Service account rate limit exceeded for {identifier}")
                return False

            return True
        except (redis.ConnectionError, redis.TimeoutError) as e:
            logger.error(
                f"⚠️ Redis connection failed for service account rate limiting: {e}. Failing open."
            )
            return True

    @classmethod
    def check_sse_token_rate_limit(cls, user_id: int) -> bool:
        """
        Check if SSE token request is within rate limits.

        Args:
            user_id: User ID requesting SSE token

        Returns:
            True if within limits, False if rate limited
        """
        if not config.rate_limit_enabled:
            return True

        try:
            redis_client = get_rate_limit_client()  # Use centralized client

            minute_key = f"sse_token_limit:{user_id}:{int(time.time() // 60)}"
            count = redis_client.incr(minute_key)
            redis_client.expire(minute_key, 60)

            if count > cls.SSE_TOKEN_REQUESTS_PER_MINUTE:
                logger.warning(f"SSE token rate limit exceeded for user {user_id}")
                return False

            return True
        except (redis.ConnectionError, redis.TimeoutError) as e:
            logger.error(
                f"⚠️ Redis connection failed for SSE token rate limiting: {e}. Failing open."
            )
            return True

    @classmethod
    def record_failed_auth(cls, identifier: str) -> None:
        """
        Record a failed authentication attempt for tracking.

        Args:
            identifier: IP address or user identifier
        """
        if not config.rate_limit_enabled:
            return

        try:
            redis_client = get_rate_limit_client()  # Use centralized client

            # Track failed attempts with exponential backoff
            fail_key = f"auth_failures:{identifier}"
            failures = redis_client.incr(fail_key)

            # Exponential backoff: 1 min, 5 min, 15 min, 1 hour
            if failures <= 3:
                redis_client.expire(fail_key, 60)
            elif failures <= 6:
                redis_client.expire(fail_key, 300)
            elif failures <= 10:
                redis_client.expire(fail_key, 900)
            else:
                redis_client.expire(fail_key, 3600)

            logger.info(f"Failed auth attempt #{failures} for {identifier}")
        except (redis.ConnectionError, redis.TimeoutError) as e:
            logger.error(f"⚠️ Redis connection failed while recording failed auth: {e}")
            # Continue - not critical if we can't record this

    @classmethod
    def is_blocked(cls, identifier: str) -> bool:
        """
        Check if an identifier is temporarily blocked due to too many failures.

        Args:
            identifier: IP address or user identifier

        Returns:
            True if blocked, False otherwise
        """
        if not config.rate_limit_enabled:
            return False

        try:
            redis_client = get_rate_limit_client()  # Use centralized client

            fail_key = f"auth_failures:{identifier}"
            failures = redis_client.get(fail_key)

            if failures and int(failures) > 10:
                logger.warning(f"Identifier {identifier} is temporarily blocked")
                return True

            return False
        except (redis.ConnectionError, redis.TimeoutError) as e:
            logger.error(
                f"⚠️ Redis connection failed while checking if blocked: {e}. Failing open."
            )
            return False  # Not blocked if we can't check

    @classmethod
    def reset_limits(cls, identifier: str) -> None:
        """
        Reset rate limits for an identifier (e.g., after successful auth).

        Args:
            identifier: IP address or user identifier
        """
        try:
            redis_client = get_rate_limit_client()  # Use centralized client

            # Clear failure counter on successful auth
            fail_key = f"auth_failures:{identifier}"
            redis_client.delete(fail_key)
        except (redis.ConnectionError, redis.TimeoutError) as e:
            logger.error(f"⚠️ Redis connection failed while resetting limits: {e}")
            # Continue - not critical if we can't reset

    @classmethod
    def get_client_ip(cls, request) -> str:
        """
        Get client IP address from request.

        Which proxy headers are trusted depends on TRUSTED_PROXY_MODE; see
        users_app/utils/request_helpers.py::get_client_ip.

        Args:
            request: Django request object

        Returns:
            Client IP address, or "unknown"
        """
        return get_client_ip(request, default="unknown")
