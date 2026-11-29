"""
Celery beat tasks must be registered, and the cleanup tasks must run cleanly.

Beat only sends a task *name*. If the worker never imported the module that
defines it, every scheduled run dies with ``Received unregistered task`` and
nothing surfaces to the caller. That was the state of
``purplex/problems_app/tasks/cleanup.py`` (#197): scheduled, never imported.
"""

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytestmark = [pytest.mark.unit]

REPO_ROOT = Path(__file__).resolve().parents[2]
CLEANUP = "purplex.problems_app.tasks.cleanup"
FACTORY = "purplex.problems_app.services.docker_service_factory"


# ─── 1. Every beat entry names a registered task ─────────────────────────────

# Runs in a fresh interpreter: inside the pytest process other tests import
# task modules directly, which would register them and hide a missing import.
# import_default_modules() is what a worker runs at startup; it fires the
# autodiscovery that app.autodiscover_tasks() queued.
_REGISTRATION_PROBE = textwrap.dedent(
    """
    import json

    import django

    django.setup()

    from purplex.celery_simple import app

    app.loader.import_default_modules()

    scheduled = {
        entry: spec["task"] for entry, spec in app.conf.beat_schedule.items()
    }
    missing = {
        entry: task for entry, task in scheduled.items() if task not in app.tasks
    }
    print("RESULT=" + json.dumps({"scheduled": scheduled, "missing": missing}))
    """
)


def _probe_beat_registration():
    import json

    result = subprocess.run(
        [sys.executable, "-c", _REGISTRATION_PROBE],
        cwd=REPO_ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    lines = [ln for ln in result.stdout.splitlines() if ln.startswith("RESULT=")]
    assert lines, f"probe printed no result:\n{result.stdout}\n{result.stderr}"
    return json.loads(lines[-1].removeprefix("RESULT="))


class TestBeatScheduleRegistration:
    def test_every_beat_task_is_registered_after_autodiscovery(self):
        outcome = _probe_beat_registration()

        assert outcome["scheduled"], "beat_schedule is empty; the probe is broken"
        assert outcome["missing"] == {}, (
            "beat_schedule names tasks the worker never registers: "
            f"{outcome['missing']}"
        )


# ─── 2. log_pool_metrics reads the shared service ────────────────────────────


class TestLogPoolMetrics:
    @pytest.fixture(autouse=True)
    def _no_private_service(self):
        """Fail (instead of starting real containers) on a private service."""
        with patch(
            "purplex.problems_app.services.docker_execution_service"
            ".DockerExecutionService"
        ) as private_cls:
            yield
        assert private_cls.call_count == 0, (
            "log_pool_metrics built its own DockerExecutionService instead of "
            "using the shared one"
        )

    def test_reads_metrics_from_the_shared_service(self):
        from purplex.problems_app.tasks.cleanup import log_pool_metrics

        shared = MagicMock()
        shared.get_pool_metrics.return_value = {"pool_size": 3}

        with patch(f"{FACTORY}.get_shared_docker_service", return_value=shared):
            assert log_pool_metrics() == {"pool_size": 3}

        shared.get_pool_metrics.assert_called_once_with()
        shared.close.assert_not_called()

    def test_does_not_build_a_service_per_call(self):
        """One shared service per worker, however often the task fires.

        A DockerExecutionService owns a container pool and a health-monitor
        thread, and closing one removes every ``purplex-pool`` container on
        the host, including the ones the live shared pool is using.
        """
        from purplex.problems_app.services.docker_service_factory import (
            DockerServiceFactory,
        )
        from purplex.problems_app.tasks.cleanup import log_pool_metrics

        factory = DockerServiceFactory()
        saved = factory._service
        factory._service = None
        try:
            with patch(f"{FACTORY}.DockerExecutionService") as service_cls:
                service_cls.return_value._closed = False
                service_cls.return_value.get_pool_metrics.return_value = {
                    "pool_size": 5
                }

                results = [log_pool_metrics() for _ in range(3)]

            assert results == [{"pool_size": 5}] * 3
            assert service_cls.call_count == 1
            service_cls.return_value.close.assert_not_called()
        finally:
            factory._service = saved

    def test_reports_an_error_when_docker_is_unavailable(self):
        from purplex.problems_app.tasks.cleanup import log_pool_metrics

        with patch(
            f"{FACTORY}.get_shared_docker_service",
            side_effect=RuntimeError("docker daemon down"),
        ):
            assert log_pool_metrics() == {"error": "docker daemon down"}


# ─── 3. prune_orphaned_containers runs against the Docker SDK shape ──────────


def _container(container_id, created):
    container = MagicMock()
    container.id = container_id
    container.attrs = {"Created": created}
    return container


class TestPruneOrphanedContainers:
    def test_removes_exited_and_stale_created_pool_containers(self):
        from purplex.problems_app.tasks.cleanup import prune_orphaned_containers

        exited = _container("a" * 64, "2020-01-01T00:00:00.123456789Z")
        # Docker reports nanosecond timestamps; the task must parse them.
        stale = _container("b" * 64, "2020-01-01T00:00:00.123456789Z")
        fresh = _container("c" * 64, "2999-01-01T00:00:00.123456789Z")

        # Running pool containers: one in use by a live pool, one abandoned
        # by a worker that died more than 24 hours ago.
        in_use = _container("d" * 64, "2999-01-01T00:00:00.123456789Z")
        abandoned = _container("e" * 64, "2020-01-01T00:00:00.123456789Z")

        client = MagicMock()
        client.containers.list.side_effect = lambda all, filters: {
            "exited": [exited],
            "created": [stale, fresh],
            "running": [in_use, abandoned],
        }[filters["status"]]

        with patch("docker.from_env", return_value=client):
            result = prune_orphaned_containers()

        assert result["removed"] == 3
        assert result["errors"] == 0
        exited.remove.assert_called_once_with(force=True)
        stale.remove.assert_called_once_with(force=True)
        fresh.remove.assert_not_called()
        abandoned.remove.assert_called_once_with(force=True)
        in_use.remove.assert_not_called()
        for call in client.containers.list.call_args_list:
            assert call.kwargs["filters"]["label"] == "purplex-pool=true"
        client.close.assert_called_once_with()

    def test_running_container_within_rotation_age_is_never_removed(self, settings):
        """The age limit follows POOL_CONTAINER_MAX_AGE when that is long.

        A live pool keeps a container for up to POOL_CONTAINER_MAX_AGE, so
        with a 2-day rotation a 30-hour-old running container is still in use.
        """
        from datetime import timedelta

        from django.utils import timezone

        from purplex.problems_app.tasks.cleanup import prune_orphaned_containers

        settings.CODE_EXECUTION = {
            **settings.CODE_EXECUTION,
            "POOL_CONTAINER_MAX_AGE": 2 * 24 * 3600,
        }

        def aged(container_id, hours):
            created = timezone.now() - timedelta(hours=hours)
            return _container(container_id, created.isoformat().replace("+00:00", "Z"))

        in_use = aged("a" * 64, hours=30)
        abandoned = aged("b" * 64, hours=100)

        client = MagicMock()
        client.containers.list.side_effect = lambda all, filters: (
            [in_use, abandoned] if filters["status"] == "running" else []
        )

        with patch("docker.from_env", return_value=client):
            result = prune_orphaned_containers()

        assert result["removed"] == 1
        in_use.remove.assert_not_called()
        abandoned.remove.assert_called_once_with(force=True)
