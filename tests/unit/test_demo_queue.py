"""The demo Celery queue: enqueue helper, compose workers, depth guard, settings.

Demo visitors' submissions go to ``settings.DEMO_CELERY_QUEUE`` ("demo"),
which only the ``celery-demo`` worker consumes. A queue nobody consumes
strands its tasks, and a demo worker that also consumed "celery" would run
enrolled students' code on the demo daemon, so the compose commands are
checked here.
"""

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import redis
from django.conf import settings

from purplex.celery_simple import app
from purplex.problems_app.handlers.base import enqueue
from purplex.problems_app.services import demo_queue_service
from purplex.problems_app.services.demo_queue_service import demo_queue_is_healthy

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION_COMPOSE = REPO_ROOT / "config" / "docker" / "production.yml"
COMPOSE_FILES = [
    PRODUCTION_COMPOSE,
    REPO_ROOT / "docker-compose.yml",
    REPO_ROOT / "config" / "docker" / "development.yml",
]


def _compose_services(path: Path) -> dict[str, dict]:
    """Each service's one-line ``command`` and list-form ``environment``.

    PyYAML is not a project dependency, and these files keep one layout:
    services at two-space indent, ``command:`` on one line, environment as
    ``- KEY=VALUE`` items. Multi-line commands (``command: >``) are kept as
    ``>``; no worker uses one, and the tests assert the workers were found.
    """
    services: dict[str, dict] = {}
    current = None
    section = None
    in_services = False
    for line in path.read_text().splitlines():
        if re.match(r"^\S", line):
            in_services = line.startswith("services:")
            current = None
            continue
        if not in_services:
            continue
        if match := re.match(r"^  ([\w-]+):\s*$", line):
            current = services.setdefault(match[1], {"command": None, "env": {}})
            section = None
        elif current is None:
            continue
        elif match := re.match(r"^    command:\s*(.*)$", line):
            current["command"] = match[1].strip()
        elif match := re.match(r"^    (\w+):", line):
            section = match[1]
        elif section == "environment" and (
            match := re.match(r"^      - (\w+)=(.*)$", line)
        ):
            current["env"][match[1]] = match[2]
    return services


def _worker_queues(command: str) -> list[str] | None:
    """The queues a ``celery ... worker`` command consumes; None without -Q."""
    args = shlex.split(command)
    for i, arg in enumerate(args):
        if arg in ("-Q", "--queues"):
            return args[i + 1].split(",")
        if arg.startswith("--queues="):
            return arg.split("=", 1)[1].split(",")
    return None


def _workers(path: Path) -> dict[str, str]:
    return {
        name: service["command"]
        for name, service in _compose_services(path).items()
        if service["command"] and " worker" in service["command"]
    }


# ─── enqueue ───────────────────────────────────────────────────


class TestEnqueue:
    def test_passes_the_context_queue(self):
        task = MagicMock()
        enqueue(task, [1, 2], "tid", {"celery_queue": "demo"})

        task.apply_async.assert_called_once_with(
            args=[1, 2], task_id="tid", queue="demo"
        )

    @pytest.mark.parametrize("context", [{}, {"celery_queue": None}])
    def test_without_a_queue_passes_no_queue_option(self, context):
        """Exactly today's call, so Celery's default routing is unchanged."""
        task = MagicMock()
        enqueue(task, [1], "tid", context)

        task.apply_async.assert_called_once_with(args=[1], task_id="tid")

    def test_returns_the_async_result(self):
        task = MagicMock()
        assert enqueue(task, [], "tid", {}) is task.apply_async.return_value

    def test_eager_mode_still_runs_the_task(self, settings):
        """E2E runs with CELERY_EAGER=true; a queue must not break that."""
        settings.CELERY_TASK_ALWAYS_EAGER = True
        assert app.conf.task_always_eager is True  # never publish to the broker
        accumulate = app.tasks["celery.accumulate"]

        result = enqueue(accumulate, [1, 2], "eager-tid", {"celery_queue": "demo"})

        assert result.id == "eager-tid"
        assert result.get(timeout=5) == (1, 2)


# ─── compose workers ───────────────────────────────────────────


class TestComposeWorkers:
    def test_celery_demo_consumes_exactly_the_demo_queue(self):
        workers = _workers(PRODUCTION_COMPOSE)

        assert "celery-demo" in workers
        command = workers["celery-demo"]
        assert _worker_queues(command) == [settings.DEMO_CELERY_QUEUE] == ["demo"]
        assert "demo@%h" in shlex.split(command)

    def test_main_worker_consumes_only_the_default_queue(self):
        """Without -Q a worker consumes task_default_queue ("celery") only."""
        workers = _workers(PRODUCTION_COMPOSE)

        assert "celery" in workers
        assert _worker_queues(workers["celery"]) is None
        assert app.conf.task_default_queue == "celery"
        assert app.conf.task_queues is None

    @pytest.mark.parametrize("path", COMPOSE_FILES, ids=lambda p: p.name)
    def test_no_other_worker_consumes_the_demo_queue(self, path):
        workers = _workers(path)

        assert workers, f"no celery worker found in {path}"
        for name, command in workers.items():
            if name == "celery-demo":
                continue
            assert "demo" not in (_worker_queues(command) or []), name

    def test_celery_demo_uses_its_own_daemon_and_tighter_limits(self):
        services = _compose_services(PRODUCTION_COMPOSE)
        demo_env = services["celery-demo"]["env"]
        main_env = services["celery"]["env"]

        assert "dind-demo" in services
        assert demo_env["DOCKER_HOST"] == "tcp://dind-demo:2375"
        assert main_env["DOCKER_HOST"] == "tcp://dind:2375"
        assert demo_env["DOCKER_POOL_SIZE"] == "2"
        # Production defaults the main worker runs with (settings/base.py).
        assert int(demo_env["CODE_EXEC_MAX_TIME"]) < 5
        assert int(demo_env["CODE_EXEC_MAX_MEMORY"].rstrip("m")) < 256
        assert int(demo_env["CODE_EXEC_MAX_CPU"]) < 50
        assert int(demo_env["RATE_LIMIT_SUBMIT_PER_MINUTE"]) < 20


CD_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "cd.yml"


def _step_commands(name: str) -> list[str]:
    """The non-comment lines of a cd.yml step's ``run: |`` block."""
    lines = CD_WORKFLOW.read_text().splitlines()
    start = lines.index(f"      - name: {name}")
    commands = []
    for line in lines[start + 1 :]:
        if line.startswith("      - name:"):
            break
        text = line.strip()
        if text and not text.startswith("#") and text not in ("run: |",):
            commands.append(text)
    return commands


class TestCdDeploy:
    """The demo daemon must never keep the main site down (GitHub ``run``
    steps are ``bash -e``: any failing command aborts the deploy)."""

    def test_main_deploy_never_touches_the_demo_services(self):
        commands = _step_commands("Deploy to production")
        assert commands, "Deploy step not found"
        for command in commands:
            if "--scale" in command:
                continue
            assert "dind-demo" not in command, command
            assert "celery-demo" not in command, command
        starts = [
            c for c in commands if re.search(r"compose .* up -d\s*(--scale|$)", c)
        ]
        assert starts == [
            "docker compose -f config/docker/production.yml up -d "
            "--scale dind-demo=0 --scale celery-demo=0"
        ]

    def test_migrations_run_before_the_new_code_starts(self):
        commands = _step_commands("Deploy to production")
        migrate = next(i for i, c in enumerate(commands) if "manage.py migrate" in c)
        start = next(i for i, c in enumerate(commands) if "--scale" in c)
        assert migrate < start
        assert "run --rm --no-deps app" in commands[migrate]

    def test_demo_worker_step_cannot_fail_the_deploy(self):
        commands = _step_commands("Start demo worker (allowed to fail)")
        script = "\n".join(commands)
        assert commands[0] == "cd /opt/purplex"
        assert commands[1].startswith("if docker compose")
        assert "DOCKER_HOST=tcp://dind-demo:2375" in script
        assert "up -d celery-demo; then" in script
        assert commands[-1] == "fi"
        assert "else" in commands


# ─── queue-depth guard ─────────────────────────────────────────


def _broker_with_depth(depth=None, error=None):
    client = MagicMock()
    client.__enter__.return_value = client
    if error is not None:
        client.llen.side_effect = error
    else:
        client.llen.return_value = depth
    return patch.object(
        demo_queue_service.redis.Redis, "from_url", return_value=client
    ), client


class TestDemoQueueGuard:
    def test_healthy_when_the_queue_is_short(self, settings):
        settings.DEMO_QUEUE_MAX_DEPTH = 10
        patcher, client = _broker_with_depth(3)
        with patcher as from_url:
            assert demo_queue_is_healthy() is True

        client.llen.assert_called_once_with("demo")
        assert from_url.call_args.args[0] == app.conf.broker_url

    def test_healthy_at_exactly_the_maximum(self, settings):
        settings.DEMO_QUEUE_MAX_DEPTH = 10
        patcher, _ = _broker_with_depth(10)
        with patcher:
            assert demo_queue_is_healthy() is True

    def test_unhealthy_when_the_queue_is_too_deep(self, settings):
        settings.DEMO_QUEUE_MAX_DEPTH = 10
        patcher, _ = _broker_with_depth(11)
        with patcher:
            assert demo_queue_is_healthy() is False

    @pytest.mark.parametrize(
        "error", [redis.ConnectionError("down"), redis.TimeoutError("slow")]
    )
    def test_unhealthy_when_redis_is_down(self, error):
        patcher, _ = _broker_with_depth(error=error)
        with patcher:
            assert demo_queue_is_healthy() is False

    def test_unhealthy_when_redis_refuses_the_connection(self, settings, monkeypatch):
        """A real client against a port nothing listens on."""
        monkeypatch.delenv("CELERY_BROKER_URL", raising=False)
        settings.CELERY_BROKER_URL = "redis://127.0.0.1:1/0"
        assert app.conf.broker_url == "redis://127.0.0.1:1/0"

        assert demo_queue_is_healthy() is False

    def test_reads_the_configured_queue(self, settings):
        settings.DEMO_CELERY_QUEUE = "other-demo"
        patcher, client = _broker_with_depth(0)
        with patcher:
            demo_queue_is_healthy()

        client.llen.assert_called_once_with("other-demo")


# ─── settings defaults ─────────────────────────────────────────


class TestDemoSettingsDefaults:
    def test_defaults(self):
        """Fresh interpreter with none of the variables set."""
        names = ("DEMO_EMBED_ENABLED", "DEMO_CELERY_QUEUE", "DEMO_QUEUE_MAX_DEPTH")
        env = {k: v for k, v in os.environ.items() if k not in names}
        probe = (
            "import django; django.setup();"
            "from django.conf import settings as s;"
            "print(s.DEMO_EMBED_ENABLED, s.DEMO_CELERY_QUEUE, s.DEMO_QUEUE_MAX_DEPTH)"
        )
        out = subprocess.run(
            [sys.executable, "-c", probe],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

        assert out.returncode == 0, out.stderr
        assert out.stdout.split()[-3:] == ["False", "demo", "50"]

    def test_environment_variables_reach_the_settings(self):
        env = {
            **os.environ,
            "DEMO_EMBED_ENABLED": "true",
            "DEMO_CELERY_QUEUE": "demo2",
            "DEMO_QUEUE_MAX_DEPTH": "7",
        }
        probe = (
            "import django; django.setup();"
            "from django.conf import settings as s;"
            "print(s.DEMO_EMBED_ENABLED, s.DEMO_CELERY_QUEUE, s.DEMO_QUEUE_MAX_DEPTH)"
        )
        out = subprocess.run(
            [sys.executable, "-c", probe],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

        assert out.returncode == 0, out.stderr
        assert out.stdout.split()[-3:] == ["True", "demo2", "7"]
