"""Probe history and counters live in the Redis database the settings name.

The database was hard-coded to 2, so two test runs, or a deployment set up
for another database, shared probe data. Runs against real Redis.
"""

import json

import pytest

from purplex.problems_app.services import probe_service
from purplex.problems_app.services.probe_service import ProbeService
from purplex.utils import redis_client
from tests.factories import ProbeableCodeProblemFactory

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

CONFIGURED_DB = 11


@pytest.fixture
def configured_db(settings, monkeypatch):
    """A direct client for the database the settings now name."""
    settings.REDIS_RATE_LIMIT_DB = CONFIGURED_DB
    # The client is created once per process: make the next use read the
    # settings again, and restore the original client afterwards.
    monkeypatch.setattr(redis_client, "_rate_limit_client", None)
    client = redis_client.RedisClientManager._create_client(
        db=CONFIGURED_DB, max_connections=1, purpose="test"
    )
    yield client
    client.close()


def test_probe_data_is_kept_in_the_configured_database(configured_db, user):
    problem = ProbeableCodeProblemFactory()
    suffix = f"{problem.id}:{user.id}"
    history_key = f"{probe_service.PROBE_HISTORY_PREFIX}{suffix}"
    count_key = f"{probe_service.PROBE_COUNT_PREFIX}{suffix}"

    assert ProbeService._take_probe(problem, user.id)
    ProbeService._record_probe(problem, user.id, {"x": 5}, 10)

    try:
        stored = [json.loads(e) for e in configured_db.lrange(history_key, 0, -1)]
        assert [(e["input"], e["output"]) for e in stored] == [({"x": 5}, 10)]
        assert configured_db.get(count_key) == "1"
        [entry] = ProbeService.get_probe_history(problem.id, user.id)
        assert entry["input"] == {"x": 5}
    finally:
        redis_client.get_rate_limit_client().delete(history_key, count_key)
