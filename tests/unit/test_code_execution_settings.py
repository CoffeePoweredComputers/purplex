"""CODE_EXECUTION must be live config, and the blocklist it loads must be sane.

``settings`` is deliberately NOT mocked here. The older service tests patch the
``settings`` object with a hand-written dict, which is how the real setting
went missing unnoticed (issue #179): ``purplex/settings/security.py`` defined
``CODE_EXECUTION`` but nothing imported it, so the service ran on its in-code
fallbacks and ``DOCKER_POOL_ENABLED`` did nothing.
"""

import os
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings

from purplex.config.environment import Config, Environment
from purplex.problems_app.services.docker_execution_service import (
    DockerExecutionService,
)

pytestmark = pytest.mark.unit

# Every key DockerExecutionService.__init__ reads.
KEYS_THE_SERVICE_READS = {
    "MAX_EXECUTION_TIME",
    "MAX_MEMORY",
    "MAX_CPU_PERCENT",
    "COMPILE_TIMEOUT",
    "DOCKER_IMAGE",
    "FORBIDDEN_IMPORTS",
    "FORBIDDEN_BUILTINS",
    "RATE_LIMIT_PER_MINUTE",
    "LOG_EXECUTIONS",
    "POOL_ENABLED",
    "POOL_SIZE",
    "POOL_HEALTH_CHECK_INTERVAL",
    "POOL_CONTAINER_MAX_AGE",
}

# Standard-library modules that student and AI-generated solutions rely on.
ORDINARY_MODULES = [
    "math",
    "collections",
    "itertools",
    "functools",
    "string",
    "re",
    "typing",
    "dataclasses",
    "heapq",
    "bisect",
    "random",
]


@pytest.fixture
def real_settings_service():
    """A DockerExecutionService built from the real Django settings.

    Only the Docker daemon is faked; the configuration path is the real one.
    """
    with (
        patch("docker.from_env", return_value=MagicMock()),
        patch.object(DockerExecutionService, "_ensure_image_exists"),
        patch.object(DockerExecutionService, "_init_pool"),
        patch.object(DockerExecutionService, "_start_health_monitor"),
    ):
        service = DockerExecutionService()
    yield service
    service._closed = True


class TestCodeExecutionSettingIsLoaded:
    def test_setting_exists_and_is_populated(self):
        assert hasattr(settings, "CODE_EXECUTION"), (
            "settings.CODE_EXECUTION is missing: the sandbox is running on "
            "in-code fallbacks and DOCKER_POOL_* / CODE_EXEC_* do nothing"
        )
        assert KEYS_THE_SERVICE_READS <= set(settings.CODE_EXECUTION)

    def test_setting_has_no_keys_the_service_ignores(self):
        """A key nobody reads is a knob that silently does nothing."""
        assert set(settings.CODE_EXECUTION) == KEYS_THE_SERVICE_READS

    def test_blocklists_are_not_empty(self):
        assert "os" in settings.CODE_EXECUTION["FORBIDDEN_IMPORTS"]
        assert "subprocess" in settings.CODE_EXECUTION["FORBIDDEN_IMPORTS"]
        assert "open" in settings.CODE_EXECUTION["FORBIDDEN_BUILTINS"]

    def test_service_uses_the_configured_values(self, real_settings_service):
        cfg = settings.CODE_EXECUTION
        service = real_settings_service
        assert service.pool_size == cfg["POOL_SIZE"]
        assert service.pool_enabled == cfg["POOL_ENABLED"]
        assert service.rate_limit_per_minute == cfg["RATE_LIMIT_PER_MINUTE"]
        assert service.max_execution_time == cfg["MAX_EXECUTION_TIME"]
        assert service.max_memory == cfg["MAX_MEMORY"]
        assert service.max_cpu_percent == cfg["MAX_CPU_PERCENT"]
        assert service.compile_timeout == cfg["COMPILE_TIMEOUT"]
        assert service.docker_image == cfg["DOCKER_IMAGE"]
        assert service.forbidden_imports == cfg["FORBIDDEN_IMPORTS"]
        assert service.forbidden_builtins == cfg["FORBIDDEN_BUILTINS"]
        assert service.forbidden_imports, "import blocklist loaded empty"
        assert service.forbidden_builtins, "builtin blocklist loaded empty"

    def test_environment_variables_reach_the_setting(self):
        """DOCKER_POOL_ENABLED=false (set by the e2e workflow) must turn the pool off.

        Settings are read once at import, so this needs a fresh interpreter.
        """
        env = {
            **os.environ,
            "DOCKER_POOL_ENABLED": "false",
            "DOCKER_POOL_SIZE": "7",
            "RATE_LIMIT_SUBMIT_PER_MINUTE": "13",
        }
        probe = (
            "import django; django.setup();"
            "from django.conf import settings as s; c = s.CODE_EXECUTION;"
            "print(c['POOL_ENABLED'], c['POOL_SIZE'], c['RATE_LIMIT_PER_MINUTE'])"
        )
        out = subprocess.run(
            [sys.executable, "-c", probe],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert out.returncode == 0, out.stderr
        assert out.stdout.split()[-3:] == ["False", "7", "13"]


class TestPoolSizeDefault:
    """With DOCKER_POOL_SIZE unset the pool is 5 containers in every environment.

    Five is what every deployment actually ran while the setting was not
    loaded (the in-code fallback). A larger default would multiply warm
    containers on deploy, since each process that executes code has its own
    pool.
    """

    @pytest.mark.parametrize("env_name", [env.value for env in Environment])
    def test_default_is_five_in_every_environment(self, monkeypatch, env_name):
        monkeypatch.setenv("PURPLEX_ENV", env_name)
        monkeypatch.setenv("DJANGO_SECRET_KEY", "x" * 50)
        monkeypatch.setenv("USE_MOCK_FIREBASE", "false")
        monkeypatch.setenv("USE_MOCK_OPENAI", "false")
        monkeypatch.delenv("DJANGO_DEBUG", raising=False)
        monkeypatch.delenv("DOCKER_POOL_SIZE", raising=False)

        assert Config().docker_pool_size == 5

    def test_environment_variable_overrides_the_default(self, monkeypatch):
        monkeypatch.setenv("DOCKER_POOL_SIZE", "12")

        assert Config().docker_pool_size == 12

    def test_setting_defaults_to_five(self):
        """The default reaches settings.CODE_EXECUTION (fresh interpreter)."""
        env = {k: v for k, v in os.environ.items() if k != "DOCKER_POOL_SIZE"}
        probe = (
            "import django; django.setup();"
            "from django.conf import settings as s;"
            "print(s.CODE_EXECUTION['POOL_SIZE'])"
        )
        out = subprocess.run(
            [sys.executable, "-c", probe],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert out.returncode == 0, out.stderr
        assert out.stdout.split()[-1] == "5"


class TestRealBlocklistRejectsWhatItShould:
    @pytest.mark.parametrize(
        "module",
        ["os", "subprocess", "socket", "pickle", "importlib", "builtins"],
    )
    def test_forbidden_import_rejected(self, real_settings_service, module):
        with pytest.raises(ValueError, match="Forbidden import detected"):
            real_settings_service._validate_code(f"import {module}\n")

    def test_forbidden_from_import_rejected(self, real_settings_service):
        module = "os"
        with pytest.raises(ValueError, match="Forbidden import detected"):
            real_settings_service._validate_code(f"from {module}.path import join\n")

    def test_forbidden_import_in_a_list_rejected(self, real_settings_service):
        """``import math, os`` slipped past the old substring match."""
        module = "os"
        with pytest.raises(ValueError, match="Forbidden import detected"):
            real_settings_service._validate_code(f"import math, {module}\n")

    @pytest.mark.parametrize(
        "builtin",
        ["open", "input", "eval", "exec", "compile", "__import__", "delattr", "vars"],
    )
    def test_forbidden_builtin_call_rejected(self, real_settings_service, builtin):
        with pytest.raises(ValueError, match="Forbidden function detected"):
            real_settings_service._validate_code(f"x = {builtin}('a')\n")

    @pytest.mark.parametrize(
        "code",
        [
            "import builtins\nf = builtins.open('/etc/passwd')\n",
            "from builtins import open as o\nf = o('/etc/passwd')\n",
            "import builtins as b\nb.eval('1')\n",
        ],
        ids=["import", "from_import", "aliased"],
    )
    def test_builtins_module_cannot_be_used_to_reach_blocked_builtins(
        self, real_settings_service, code
    ):
        """``builtins.open`` is an attribute call, which the by-name check misses."""
        with pytest.raises(ValueError, match="Forbidden import detected: builtins"):
            real_settings_service._validate_code(code)

    def test_unparseable_code_still_goes_through_the_blocklist(
        self, real_settings_service
    ):
        """Code that is not valid Python on its own must not skip the checks."""
        module = "os"
        with pytest.raises(ValueError, match="Forbidden import detected"):
            real_settings_service._validate_code(f"import {module}; x = (1 \\")


class TestTrimmedDenylistAcceptsOrdinaryIntrospection:
    """``sys`` and getattr/hasattr/setattr/dir are ordinary Python.

    They are off the denylist for all code, including AI-generated EiPL
    variations, which use them routinely.
    """

    @pytest.mark.parametrize(
        "code",
        [
            "import sys\n\ndef f(xs):\n    best = sys.maxsize\n    return min(xs, default=best)\n",
            "import sys\nsys.setrecursionlimit(5000)\n\ndef f(n):\n    return 0 if n == 0 else 1 + f(n - 1)\n",
            "from sys import maxsize\n\ndef f():\n    return maxsize\n",
            "def f(obj):\n    return getattr(obj, 'name', None)\n",
            "def f(obj):\n    return hasattr(obj, '__len__')\n",
            "def f(obj):\n    setattr(obj, 'seen', True)\n    return obj\n",
            "def f(obj):\n    return [n for n in dir(obj) if not n.startswith('_')]\n",
        ],
        ids=[
            "sys.maxsize",
            "sys.setrecursionlimit",
            "from_sys_import",
            "getattr",
            "hasattr",
            "setattr",
            "dir",
        ],
    )
    def test_accepted(self, real_settings_service, code):
        real_settings_service._validate_code(code)

    def test_denylists_no_longer_carry_the_trimmed_names(self):
        assert "sys" not in settings.CODE_EXECUTION["FORBIDDEN_IMPORTS"]
        assert not {"getattr", "hasattr", "setattr", "dir"} & set(
            settings.CODE_EXECUTION["FORBIDDEN_BUILTINS"]
        )

    @pytest.mark.parametrize(
        "name",
        [
            "eval",
            "exec",
            "compile",
            "__import__",
            "open",
            "file",
            "input",
            "raw_input",
            "globals",
            "locals",
            "vars",
            "delattr",
        ],
    )
    def test_builtins_that_stay_blocked(self, name):
        assert name in settings.CODE_EXECUTION["FORBIDDEN_BUILTINS"]

    @pytest.mark.parametrize(
        "name",
        [
            "os",
            "subprocess",
            "socket",
            "requests",
            "urllib",
            "http",
            "ftplib",
            "telnetlib",
            "ssl",
            "pickle",
            "shelve",
            "marshal",
            "importlib",
            "builtins",
        ],
    )
    def test_imports_that_stay_blocked(self, name):
        assert name in settings.CODE_EXECUTION["FORBIDDEN_IMPORTS"]


class TestRealBlocklistAcceptsOrdinaryCode:
    """Loading the real blocklist must not start failing ordinary solutions."""

    @pytest.mark.parametrize("module", ORDINARY_MODULES)
    def test_plain_import_allowed(self, real_settings_service, module):
        real_settings_service._validate_code(f"import {module}\n")

    @pytest.mark.parametrize("module", ORDINARY_MODULES)
    def test_from_import_allowed(self, real_settings_service, module):
        real_settings_service._validate_code(f"from {module} import *\n")

    def test_typical_solution_allowed(self, real_settings_service):
        code = '''
import math
import random
import re
import string
from bisect import bisect_left
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache, reduce
from heapq import heappop, heappush
from itertools import accumulate, chain
from typing import Optional


@dataclass
class Point:
    x: int
    y: int


@lru_cache(maxsize=None)
def fib(n: int) -> int:
    return n if n < 2 else fib(n - 1) + fib(n - 2)


def most_common_word(text: str) -> Optional[str]:
    """Return the most common word, or None when there are no words."""
    words = re.findall(r"[a-z]+", text.lower())
    counts = Counter(words)
    return max(counts, key=counts.get) if counts else None


def total(values: list) -> float:
    return math.fsum(sorted(values, reverse=True)) + len(string.digits) * 0
'''
        real_settings_service._validate_code(code)

    def test_names_that_merely_contain_a_blocked_name_allowed(
        self, real_settings_service
    ):
        """``def sanitize_input(`` is not a call to ``input(``.

        Matching blocked builtins as substrings would fail every submission to
        a problem whose function is called ``sanitize_input`` or ``is_open``.
        """
        code = """
def sanitize_input(text):
    return text.strip()


def is_open(bracket):
    return bracket in "([{"


def read_file(lines):
    return [sanitize_input(line) for line in lines if not is_open(line)]


def is_dir(path):
    return path.endswith("/")
"""
        real_settings_service._validate_code(code)

    def test_blocked_words_in_comments_and_strings_allowed(self, real_settings_service):
        """Prose such as "from system input" is not an import."""
        code = '''
def dedupe(items):
    """Remove duplicates from system names, keeping order from input."""
    # read each value from file-like input and import os-agnostic names
    seen = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return seen, "from sys import nothing; import os"
'''
        real_settings_service._validate_code(code)
