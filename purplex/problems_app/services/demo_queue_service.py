"""Health of the Celery queue that runs demo visitors' submissions.

Demo submissions go to ``settings.DEMO_CELERY_QUEUE``, which only the
``celery-demo`` worker consumes. If that worker is stopped or swamped, tasks
pile up in Redis and the visitor waits forever, so the demo submit path asks
``demo_queue_is_healthy()`` first and refuses (503) when it says no.

With the Redis broker, kombu keeps a queue's waiting messages in a Redis list
whose key is the queue name itself (``kombu.transport.redis.Channel.
_q_for_pri``: messages without a priority, which is all of ours, go to the
bare name; this project sets no ``global_keyprefix``). So the depth is
``LLEN <queue>`` on the broker. Tasks a worker has already taken (prefetched
or running) are no longer in the list.
"""

import logging

import redis
from django.conf import settings

logger = logging.getLogger(__name__)

# Seconds to wait for the broker; the check runs inside a web request.
REDIS_TIMEOUT_SECONDS = 2


def demo_queue_depth() -> int:
    """Number of demo tasks waiting in the broker for a worker.

    Raises:
        redis.RedisError: The broker cannot be reached.
    """
    from purplex.celery_simple import app

    with redis.Redis.from_url(
        app.conf.broker_url,
        socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
        socket_timeout=REDIS_TIMEOUT_SECONDS,
    ) as client:
        return int(client.llen(settings.DEMO_CELERY_QUEUE))


def demo_queue_is_healthy() -> bool:
    """Whether a demo submission may be queued now.

    True when the broker answers and at most ``DEMO_QUEUE_MAX_DEPTH`` demo
    tasks are waiting; False when the queue is deeper or Redis is down.
    """
    try:
        depth = demo_queue_depth()
    except redis.RedisError as error:
        logger.error("Demo queue check failed, broker unreachable: %s", error)
        return False
    if depth > settings.DEMO_QUEUE_MAX_DEPTH:
        logger.warning(
            "Demo queue %r holds %d waiting tasks (max %d)",
            settings.DEMO_CELERY_QUEUE,
            depth,
            settings.DEMO_QUEUE_MAX_DEPTH,
        )
        return False
    return True
