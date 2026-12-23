"""PROBE_SANDBOX and ORACLE_TRANSPORT must be live configuration.

The counterpart of test_code_execution_settings.py for oracle calls: a
setting nothing reads is a knob that silently does nothing.
"""

import subprocess
import sys

import pytest
from django.conf import settings

from purplex.problems_app.services.oracle_service import oracle_limits
from tests.unit.test_settings_hygiene import REPO_ROOT, _environment_for

pytestmark = pytest.mark.unit


class RecordingDict(dict):
    def __init__(self, *args):
        super().__init__(*args)
        self.read = set()

    def __getitem__(self, key):
        self.read.add(key)
        return super().__getitem__(key)


def test_every_probe_sandbox_key_is_read(settings):
    recorder = RecordingDict(settings.PROBE_SANDBOX)
    settings.PROBE_SANDBOX = recorder
    oracle_limits()
    assert recorder.read == set(recorder)


@pytest.mark.parametrize("key", sorted(settings.PROBE_SANDBOX))
def test_every_key_changes_the_limits(settings, key):
    before = oracle_limits()
    settings.PROBE_SANDBOX = {**settings.PROBE_SANDBOX, key: "changed"}
    after = oracle_limits()
    assert [name for name in after if after[name] == "changed"]
    assert sum(before[name] != after[name] for name in after) == 1


def test_missing_key_is_an_error(settings):
    config = dict(settings.PROBE_SANDBOX)
    config.pop("MEMORY_MB")
    settings.PROBE_SANDBOX = config
    with pytest.raises(KeyError):
        oracle_limits()


def transport_in(environment, workdir, value=None):
    """ORACLE_TRANSPORT of a fresh interpreter in one environment."""
    env = _environment_for(environment, workdir)
    env.pop("ORACLE_TRANSPORT", None)
    if value is not None:
        env["ORACLE_TRANSPORT"] = value
    probe = "from django.conf import settings; print(settings.ORACLE_TRANSPORT)"
    out = subprocess.run(
        [sys.executable, "-c", probe],
        env=env,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.split()[-1]


def test_production_runs_oracles_in_docker(tmp_path):
    assert transport_in("production", tmp_path) == "docker"


def test_development_default_needs_no_docker(tmp_path):
    assert transport_in("development", tmp_path) == "process"


def test_environment_variable_is_the_rollback(tmp_path):
    assert transport_in("production", tmp_path, "process") == "process"
