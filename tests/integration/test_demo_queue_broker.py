"""The demo queue-depth guard against the real Redis broker.

The guard counts ``LLEN <queue>`` on the broker. This checks that assumption
against what Celery actually writes: a task sent through ``enqueue`` with a
``celery_queue`` must show up in exactly that count. A throwaway queue name
keeps the test away from any real demo queue.
"""

import uuid

import pytest
import redis

from purplex.celery_simple import app
from purplex.problems_app.handlers.base import enqueue
from purplex.problems_app.services.demo_queue_service import (
    demo_queue_depth,
    demo_queue_is_healthy,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def broker():
    client = redis.Redis.from_url(app.conf.broker_url, socket_connect_timeout=2)
    try:
        client.ping()
    except redis.RedisError as error:
        pytest.skip(f"Redis broker not reachable: {error}")
    yield client
    client.close()


@pytest.fixture
def throwaway_queue(settings, broker):
    name = f"demo-test-{uuid.uuid4().hex}"
    settings.DEMO_CELERY_QUEUE = name
    yield name
    broker.delete(name)


def test_enqueued_tasks_are_counted_by_the_guard(settings, broker, throwaway_queue):
    settings.CELERY_TASK_ALWAYS_EAGER = False
    assert app.conf.task_always_eager is False
    settings.DEMO_QUEUE_MAX_DEPTH = 1
    accumulate = app.tasks["celery.accumulate"]
    context = {"celery_queue": throwaway_queue}

    assert demo_queue_depth() == 0
    assert demo_queue_is_healthy() is True

    enqueue(accumulate, [1], str(uuid.uuid4()), context)
    assert demo_queue_depth() == 1
    assert broker.llen(throwaway_queue) == 1
    assert demo_queue_is_healthy() is True

    enqueue(accumulate, [2], str(uuid.uuid4()), context)
    assert demo_queue_depth() == 2
    assert demo_queue_is_healthy() is False
