"""Settings and environment selection must have no dead or broken branches.

Issue #199. Each test here pins one way the settings went wrong unnoticed:

- two ``config`` objects (``config.environment`` reached through a ``sys.path``
  hack next to ``purplex.config.environment``), each with its own cache;
- an environment the enum accepted (``staging``) that no settings module
  handled, so ``PURPLEX_ENV=staging`` crashed at import;
- a ``CELERY_TASK_ROUTES`` table that sent tasks to queues no worker consumes;
- settings keys and ``Config`` properties that nothing reads, which document
  controls (retention windows, privacy flags, tuning knobs) that do not exist.

The source scans are deliberately one-directional: they fail when something is
defined and never read. They do not prove that a reader uses the value well.
"""

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings

from purplex.config.environment import Config, Environment, config

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = REPO_ROOT / "purplex"
SETTINGS_DIR = PACKAGE_ROOT / "settings"
CONFIG_DIR = PACKAGE_ROOT / "config"


def _backend_sources() -> list[Path]:
    """Every Python file of the backend package (the Vue client is excluded)."""
    client = PACKAGE_ROOT / "client"
    return [
        path
        for path in PACKAGE_ROOT.rglob("*.py")
        if client not in path.parents and "migrations" not in path.parts
    ]


def _sources_outside(*excluded: Path) -> str:
    """Concatenated backend source, leaving out the given directories."""
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in _backend_sources()
        if not any(directory in path.parents for directory in excluded)
    )


# A deterministic stand-in for a credential: 40 letters, never a real secret.
# It contains none of the substrings the production checks reject (test, dev,
# secret, admin, demo, password, 123), which a random value could.
PLACEHOLDER_CREDENTIAL = "".join(chr(ord("a") + (i * 7) % 26) for i in range(40))


def _environment_for(env_name: str, tmp_path: Path) -> dict[str, str]:
    """A minimal, valid process environment for ``PURPLEX_ENV=env_name``.

    Built from scratch rather than from ``os.environ`` so the developer's or
    CI's own variables cannot make a broken environment look healthy (or trip
    the production weak-secret check).
    """
    credentials = tmp_path / "firebase-credentials.json"
    credentials.write_text("{}", encoding="utf-8")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(REPO_ROOT),
        "PURPLEX_ENV": env_name,
        "DJANGO_SETTINGS_MODULE": "purplex.settings",
        "DATABASE_URL": "postgresql://localhost:5432/purplex",
        "REDIS_URL": "redis://localhost:6379/0",
    }
    if env_name != "development":
        # Everything a non-development environment requires.
        env.update(
            {
                "DJANGO_SECRET_KEY": PLACEHOLDER_CREDENTIAL,
                "DJANGO_ALLOWED_HOSTS": "purplex.example.org",
                "OPENAI_API_KEY": PLACEHOLDER_CREDENTIAL,
                "FIREBASE_CREDENTIALS_PATH": str(credentials),
                "DJANGO_LOG_FILE": str(tmp_path / "django.log"),
                "ERROR_LOG_FILE": str(tmp_path / "errors.log"),
            }
        )
    return env


def _import_settings(env_name: str, tmp_path: Path) -> subprocess.CompletedProcess:
    """Import ``purplex.settings`` in a fresh interpreter.

    Settings are selected once, at import, so each environment needs its own
    process.
    """
    return subprocess.run(
        [sys.executable, "-c", "import purplex.settings"],
        env=_environment_for(env_name, tmp_path),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )


class TestOneConfigObject:
    def test_settings_use_the_same_config_object_as_the_apps(self):
        import purplex.settings.base as base_settings
        from purplex.users_app.services import (
            authentication_service,
            rate_limit_service,
        )

        assert base_settings.config is config
        assert authentication_service.config is config
        assert rate_limit_service.config is config

    def test_the_config_package_is_not_importable_under_a_second_name(self):
        """``config.environment`` would be a second module with its own state."""
        assert "config.environment" not in sys.modules

    def test_no_backend_module_imports_a_purplex_package_by_a_bare_name(self):
        """``import config`` or ``from users_app import ...`` only ever worked
        because purplex/ had been appended to ``sys.path``. Such an import
        loads a second copy of the module, with its own state.
        """
        bare_names = {
            path.stem if path.is_file() else path.name
            for path in PACKAGE_ROOT.iterdir()
            if (path.is_file() and path.suffix == ".py" and path.stem != "__init__")
            or (path.is_dir() and (path / "__init__.py").exists())
        }
        assert {"config", "users_app", "problems_app", "settings"} <= bare_names

        offenders = []
        for path in _backend_sources():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                elif isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                else:
                    continue
                if any(name.split(".")[0] in bare_names for name in names):
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}")
        assert offenders == [], f"import these through purplex.*: {offenders}"

    def test_importing_the_settings_does_not_extend_sys_path(self):
        assert str(PACKAGE_ROOT) not in sys.path


class TestEveryEnvironmentLoads:
    @pytest.mark.parametrize("environment", list(Environment), ids=lambda e: e.value)
    def test_settings_import_cleanly(self, environment, tmp_path):
        """Every value the enum accepts must select a settings module."""
        result = _import_settings(environment.value, tmp_path)
        assert result.returncode == 0, result.stderr

    def test_production_import_writes_nothing_to_stdout(self, tmp_path):
        """Import-time print() corrupts the output of every management command."""
        result = _import_settings("production", tmp_path)
        assert result.returncode == 0, result.stderr
        assert result.stdout == ""

    @pytest.mark.parametrize("name", ["staging", "test", "prod"])
    def test_an_unsupported_environment_is_rejected_by_name(self, name, tmp_path):
        """Fail when the config loads, naming the values that are supported."""
        result = _import_settings(name, tmp_path)
        assert result.returncode != 0
        assert f"Invalid PURPLEX_ENV value: '{name}'" in result.stderr
        for environment in Environment:
            assert environment.value in result.stderr

    def test_every_settings_module_belongs_to_an_environment(self):
        """No settings module may exist that the selector cannot reach."""
        modules = {
            path.stem
            for path in SETTINGS_DIR.glob("*.py")
            if path.stem not in {"__init__", "base"}
        }
        assert modules == {environment.value for environment in Environment}


class TestCeleryConfiguration:
    def test_every_task_goes_to_the_queue_the_workers_consume(self):
        """The main worker runs without -Q, so it consumes the default queue only.

        A task routed anywhere else is accepted by the broker and never run.
        (Demo submissions go to the demo queue per call, not by a route; see
        tests/unit/test_demo_queue.py.)
        """
        from purplex.celery_simple import app

        app.loader.import_default_modules()
        default_queue = app.conf.task_default_queue
        misrouted = {
            name: app.amqp.router.route({}, name)["queue"].name
            for name in app.tasks
            if not name.startswith("celery.")
            and app.amqp.router.route({}, name)["queue"].name != default_queue
        }
        assert misrouted == {}

    def test_broker_and_result_backend_default_to_redis_url(self, monkeypatch):
        """The Django settings, not celery_simple.py, supply the Redis fallback.

        Celery reads CELERY_BROKER_URL / CELERY_RESULT_BACKEND from the process
        environment first; otherwise the Django setting wins over anything
        passed to ``app.conf.update``. Removing the two settings from base.py
        would silently point Celery at Celery's own default broker.
        """
        from purplex.celery_simple import app

        monkeypatch.delenv("CELERY_BROKER_URL", raising=False)
        monkeypatch.delenv("CELERY_RESULT_BACKEND", raising=False)

        assert settings.CELERY_BROKER_URL == config.redis_url
        assert settings.CELERY_RESULT_BACKEND == config.redis_url
        assert app.conf.broker_url == config.redis_url
        assert app.conf.result_backend == config.redis_url

    @pytest.mark.parametrize(
        ("environment", "expected"),
        [
            pytest.param(
                "production",
                {
                    "task_time_limit": 1800,
                    "task_soft_time_limit": 1500,
                    "worker_prefetch_multiplier": 4,
                },
                id="production",
            ),
            pytest.param(
                "development",
                {
                    "task_time_limit": 300,
                    "task_soft_time_limit": 240,
                    "worker_prefetch_multiplier": 4,
                },
                id="development",
            ),
        ],
    )
    def test_effective_celery_values(self, environment, expected, tmp_path):
        """The values the workers really run with, read from ``app.conf``.

        The time limits come from the Django settings (``CELERY_TASK_TIME_LIMIT``
        and ``CELERY_TASK_SOFT_TIME_LIMIT``, whose defaults depend on the
        environment), so production needs its own interpreter. A long AI
        pipeline relies on the 30-minute production limit: do not lower it by
        adding a value to ``celery_simple.py`` or changing the default.
        """
        expected = {
            **expected,
            "task_serializer": "json",
            "result_serializer": "json",
            "accept_content": ["json"],
            "timezone": "UTC",
            "enable_utc": True,
            "task_track_started": True,
            "task_acks_late": True,
        }
        probe = (
            "import json; from purplex.celery_simple import app; "
            f"print(json.dumps({{k: app.conf[k] for k in {sorted(expected)!r}}}))"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe],
            env=_environment_for(environment, tmp_path),
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout.strip().splitlines()[-1]) == expected

    def test_celery_simple_sets_no_key_that_a_django_setting_overrides(self):
        """A value in ``app.conf.update()`` loses to a ``CELERY_*`` setting.

        ``config_from_object(..., namespace="CELERY")`` makes the Django
        settings win, so such a line is dead and its value misleading:
        ``task_time_limit=300`` sat here for months while production ran with
        1800. Set the value in the settings, or only here, never in both.
        """
        tree = ast.parse(
            (PACKAGE_ROOT / "celery_simple.py").read_text(encoding="utf-8")
        )
        update_calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) == "app.conf.update"
        ]
        assert len(update_calls) == 1
        keys = {keyword.arg for keyword in update_calls[0].keywords}
        assert "task_acks_late" in keys  # the scan found the real block

        settings_source = "\n".join(
            path.read_text(encoding="utf-8") for path in SETTINGS_DIR.glob("*.py")
        )
        defined = set(re.findall(r"^CELERY_(\w+)\s*=", settings_source, re.MULTILINE))
        assert "TASK_TIME_LIMIT" in defined  # the scan found the real settings

        shadowed = sorted(key for key in keys if key.upper() in defined)
        assert shadowed == []


class TestRateLimitRedisDatabase:
    """Database of probe history, probe counters, rate limits and demo caps."""

    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            # Live student data is in database 2: another default would lose it.
            pytest.param({}, 2, id="default"),
            pytest.param({"REDIS_RATE_LIMIT_DB": "8"}, 8, id="configured"),
        ],
    )
    def test_database_the_client_connects_to(self, overrides, expected, tmp_path):
        """Read from the client itself, under the production settings."""
        probe = (
            "import django; django.setup(); "
            "from purplex.utils.redis_client import get_rate_limit_client; "
            "pool = get_rate_limit_client().connection_pool; "
            "print(pool.connection_kwargs['db'])"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe],
            env={**_environment_for("production", tmp_path), **overrides},
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        assert int(result.stdout.strip().splitlines()[-1]) == expected


class TestNoUnreadSettings:
    def test_every_data_retention_window_is_read(self):
        """A retention window nobody reads documents a deletion that never runs."""
        source = _sources_outside(SETTINGS_DIR)
        unread = [key for key in settings.DATA_RETENTION if f'"{key}"' not in source]
        assert unread == []

    def test_every_privacy_flag_is_read(self):
        """A PRIVACY_* flag nobody reads looks like an enforced control."""
        base = (SETTINGS_DIR / "base.py").read_text(encoding="utf-8")
        flags = set(re.findall(r"^(PRIVACY_[A-Z_]+)\s*=", base, flags=re.M))
        assert flags, "expected at least the AI consent gate flag"
        source = _sources_outside(SETTINGS_DIR)
        assert sorted(flag for flag in flags if flag not in source) == []

    @pytest.mark.parametrize(
        "name", ["ENABLE_EIPL", "ENABLE_COURSES", "PURPLEX_ENVIRONMENT"]
    )
    def test_removed_settings_stay_removed_while_unread(self, name):
        """These were defined and never read; do not reintroduce them unread."""
        source = _sources_outside(SETTINGS_DIR, CONFIG_DIR)
        assert hasattr(settings, name) == (name in source)

    def test_every_config_property_is_read(self):
        """A Config property nobody reads advertises an env var that does nothing."""
        properties = [
            name
            for name, member in vars(Config).items()
            if isinstance(member, property)
        ]
        assert properties, "Config exposes no properties?"
        own_source = (CONFIG_DIR / "environment.py").read_text(encoding="utf-8")
        other_source = _sources_outside(CONFIG_DIR)
        unread = [
            name
            for name in properties
            if not re.search(rf"\bconfig\.{name}\b", other_source)
            and not re.search(rf"\bself\.{name}\b", own_source)
        ]
        assert unread == []
