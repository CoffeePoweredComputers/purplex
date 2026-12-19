"""Production must send its Content-Security-Policy, report-only for now.

The policy was written with django-csp 3.x names (``CSP_*``). django-csp 4,
which requirements.txt locks, ignores them, so production sent no CSP header at
all. The policy has never been enforced, so it ships report-only: browsers
report what it would block without blocking anything.
"""

import json
import re
import subprocess
import sys

import pytest

from tests.unit.test_settings_hygiene import (
    REPO_ROOT,
    SETTINGS_DIR,
    _environment_for,
)

pytestmark = pytest.mark.unit

# Routes that answer without a database: the policy is added by middleware, so
# any response carries it.
ROUTES = ["/health/", "/api/csrf/", "/django-admin/login/", "/no-such-page/"]

PROBE = f"""
import json
import django

django.setup()
from django.test import Client

client = Client()
out = {{}}
for path in {ROUTES!r}:
    response = client.get(path, secure=True, HTTP_HOST="purplex.example.org")
    out[path] = {{
        "status": response.status_code,
        "enforced": response.headers.get("Content-Security-Policy"),
        "report_only": response.headers.get("Content-Security-Policy-Report-Only"),
    }}
print(json.dumps(out))
"""


def _directives(header: str) -> dict[str, list[str]]:
    directives = {}
    for part in header.split(";"):
        name, *sources = part.split()
        directives[name] = sources
    return directives


@pytest.fixture(scope="module")
def production_responses(tmp_path_factory):
    result = subprocess.run(
        [sys.executable, "-c", PROBE],
        env=_environment_for("production", tmp_path_factory.mktemp("csp")),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("path", ROUTES)
def test_production_sends_the_policy_report_only(production_responses, path):
    response = production_responses[path]
    assert response["status"] < 500, response
    assert response["enforced"] is None
    assert response["report_only"], f"no CSP header on {path}"

    directives = _directives(response["report_only"])
    assert directives["default-src"] == ["'self'"]
    assert directives["object-src"] == ["'none'"]
    assert directives["base-uri"] == ["'self'"]
    assert directives["form-action"] == ["'self'"]
    # Origins the frontend really loads from.
    assert "https://cdn.jsdelivr.net" in directives["script-src"]  # Ace basePath
    assert "https://static.cloudflareinsights.com" in directives["script-src"]
    assert "https://cloudflareinsights.com" in directives["connect-src"]
    assert "https://*.firebaseapp.com" in directives["frame-src"]
    assert "https://identitytoolkit.googleapis.com" in directives["connect-src"]
    assert "https://fonts.googleapis.com" in directives["style-src"]
    assert "https://pythontutor.com" in directives["frame-src"]


def test_no_django_csp_3_setting_names_remain():
    """django-csp 4 ignores ``CSP_*`` names; ``csp.E001`` also rejects them."""
    for path in SETTINGS_DIR.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*CSP_\w+\s*=", source, re.MULTILINE), path
