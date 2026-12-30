"""Framing headers: /embed/ may be framed by any HTTPS site (a SPLICE embed by
any HTTP site too), nothing else may.

Django: the embed view drops X-Frame-Options and adds Content-Security-Policy
frame-ancestors to the site policy (none in production); every other response
keeps X-Frame-Options and a policy, if any, without frame-ancestors. nginx: ``location /embed/`` drops the
server-level X-Frame-Options and repeats every other security header.
"""

import ipaddress
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.test import Client, override_settings

from purplex.embed import views
from tests.factories import (
    EmbedFactory,
    LtiEmbedFactory,
    PrairieLearnIntegrationFactory,
)
from tests.unit.test_settings_hygiene import REPO_ROOT, _environment_for

pytestmark = pytest.mark.unit

NGINX_DIR = REPO_ROOT / "nginx"

SITE_POLICY = {
    "DIRECTIVES": {
        "default-src": ["'self'"],
        "script-src": ["'self'", "https://www.gstatic.com"],
        "object-src": ["'none'"],
    }
}


def _directives(header: str) -> dict[str, list[str]]:
    """Parse a CSP header into {directive: [sources]}."""
    parsed = {}
    for part in header.split(";"):
        tokens = part.split()
        if tokens:
            parsed[tokens[0]] = tokens[1:]
    return parsed


@pytest.fixture
def client():
    return Client()


BUILT_HTML = "<!doctype html><title>Purplex</title><p>built embed page</p>"


@pytest.fixture
def embed(db):
    """The active demo embed the page tests load, /embed/abc123/."""
    return EmbedFactory(public_id="abc123")


@pytest.fixture(autouse=True)
def built_page(tmp_path, monkeypatch):
    """A built embed page (CI does not build the frontend)."""
    page = tmp_path / "embed.html"
    page.write_text(BUILT_HTML)
    monkeypatch.setattr(views, "BUILT_PAGE", page)
    return page


@pytest.mark.usefixtures("embed")
class TestEmbedView:
    @override_settings(DEMO_EMBED_ENABLED=False)
    def test_flag_off_is_404(self, client):
        response = client.get("/embed/abc123/")
        assert response.status_code == 404

    @override_settings(DEMO_EMBED_ENABLED=True, X_FRAME_OPTIONS="DENY", DEBUG=False)
    def test_flag_on_allows_any_https_frame_and_no_x_frame_options(self, client):
        response = client.get("/embed/abc123/")
        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/html")
        assert "X-Frame-Options" not in response
        csp = _directives(response["Content-Security-Policy"])
        assert csp["frame-ancestors"] == ["https:"]

    @override_settings(DEMO_EMBED_ENABLED=True, DEBUG=True)
    def test_debug_also_allows_the_local_test_harness(self, client):
        response = client.get("/embed/abc123/")
        csp = _directives(response["Content-Security-Policy"])
        assert csp["frame-ancestors"] == [
            "https:",
            "http://localhost:*",
            "http://127.0.0.1:*",
        ]

    @override_settings(
        DEMO_EMBED_ENABLED=True, CONTENT_SECURITY_POLICY=SITE_POLICY, DEBUG=False
    )
    def test_keeps_the_rest_of_the_site_policy(self, client):
        response = client.get("/embed/abc123/")
        csp = _directives(response["Content-Security-Policy"])
        assert csp == {
            "default-src": ["'self'"],
            "script-src": ["'self'", "https://www.gstatic.com"],
            "object-src": ["'none'"],
            "frame-ancestors": ["https:"],
        }

    @override_settings(DEMO_EMBED_ENABLED=True, DEBUG=False)
    def test_production_serves_the_built_page(self, client):
        response = client.get("/embed/abc123/")
        assert response.content.decode() == BUILT_HTML

    @override_settings(DEMO_EMBED_ENABLED=True, X_FRAME_OPTIONS="DENY", DEBUG=False)
    def test_missing_build_is_503_with_the_same_headers(self, client, built_page):
        built_page.unlink()
        response = client.get("/embed/abc123/")
        assert response.status_code == 503
        assert "X-Frame-Options" not in response
        csp = _directives(response["Content-Security-Policy"])
        assert csp["frame-ancestors"] == ["https:"]

    @override_settings(DEMO_EMBED_ENABLED=True, DEBUG=True)
    def test_development_serves_the_source_page_for_vite(self, client):
        """Vite proxies /embed/ here and serves the module script itself."""
        response = client.get("/embed/abc123/")
        assert response.status_code == 200
        assert b'src="/src/embed-main.ts"' in response.content

    @override_settings(DEMO_EMBED_ENABLED=True)
    def test_unknown_id_is_404(self, client):
        assert client.get("/embed/unknown123/").status_code == 404

    @override_settings(DEMO_EMBED_ENABLED=True)
    def test_inactive_embed_is_404(self, client, embed):
        embed.active = False
        embed.save()
        assert client.get("/embed/abc123/").status_code == 404

    @override_settings(DEMO_EMBED_ENABLED=True)
    def test_only_get_and_head(self, client):
        assert client.post("/embed/abc123/").status_code == 405
        assert client.put("/embed/abc123/").status_code == 405

    @override_settings(DEMO_EMBED_ENABLED=True, DEBUG=False)
    def test_head_answers_200_with_the_same_headers(self, client):
        """The SPLICE catalog checks an entry's address with HEAD."""
        response = client.head("/embed/abc123/")
        assert response.status_code == 200
        assert "X-Frame-Options" not in response
        csp = _directives(response["Content-Security-Policy"])
        assert csp["frame-ancestors"] == ["https:"]

    @pytest.mark.parametrize("debug", [False, True])
    def test_splice_embed_may_also_be_framed_over_http(self, client, debug):
        """The SPLICE catalog's validator frames the page from an http://
        page; a demo embed stays HTTPS-only (above)."""
        EmbedFactory(public_id="splice1", mode="splice")
        with override_settings(DEMO_EMBED_ENABLED=True, DEBUG=debug):
            response = client.get("/embed/splice1/")
        assert response.status_code == 200
        assert "X-Frame-Options" not in response
        csp = _directives(response["Content-Security-Policy"])
        assert csp["frame-ancestors"] == ["https:", "http:"]

    @pytest.mark.parametrize("debug", [False, True])
    def test_lti_embed_may_be_framed_only_by_its_registration(self, client, debug):
        LtiEmbedFactory(
            public_id="lti1",
            lti_registration__allowed_origins="https://canvas.example.edu\n"
            "https://example.instructure.com",
        )
        with override_settings(
            DEMO_EMBED_ENABLED=True, LTI_EMBED_ENABLED=True, DEBUG=debug
        ):
            response = client.get("/embed/lti1/")
        assert response.status_code == 200
        assert "X-Frame-Options" not in response
        csp = _directives(response["Content-Security-Policy"])
        assert csp["frame-ancestors"] == [
            "https://canvas.example.edu",
            "https://example.instructure.com",
        ]
        # The page learns whose storage to ask for the login state.
        assert b'<meta name="purplex-embed-mode" content="lti">' in response.content
        assert (
            b'<meta name="purplex-lti-platform" content="https://sso.example.edu">'
            in response.content
        )

    @pytest.mark.parametrize(
        ("lti_flag", "registration_active"), [(False, True), (True, False)]
    )
    def test_lti_embed_is_404_when_off(self, client, lti_flag, registration_active):
        LtiEmbedFactory(public_id="lti2", lti_registration__active=registration_active)
        with override_settings(DEMO_EMBED_ENABLED=True, LTI_EMBED_ENABLED=lti_flag):
            assert client.get("/embed/lti2/").status_code == 404

    @pytest.mark.parametrize("debug", [False, True])
    def test_prairielearn_embed_may_be_framed_only_by_its_integration(
        self, client, debug
    ):
        EmbedFactory(
            public_id="pl1",
            mode="pl",
            pl_integration=PrairieLearnIntegrationFactory(
                allowed_origins="https://pl.example.edu\nhttps://ca.prairielearn.com/"
            ),
        )
        with override_settings(
            DEMO_EMBED_ENABLED=True, PRAIRIELEARN_EMBED_ENABLED=True, DEBUG=debug
        ):
            response = client.get("/embed/pl1/")
        assert response.status_code == 200
        assert "X-Frame-Options" not in response
        csp = _directives(response["Content-Security-Policy"])
        assert csp["frame-ancestors"] == [
            "https://pl.example.edu",
            "https://ca.prairielearn.com",
        ]
        # The page learns it must wait for a launch; no secret is in it.
        assert b'<meta name="purplex-embed-mode" content="pl">' in response.content

    @pytest.mark.parametrize(
        ("pl_flag", "integration_active"), [(False, True), (True, False)]
    )
    def test_prairielearn_embed_is_404_when_off(
        self, client, pl_flag, integration_active
    ):
        EmbedFactory(
            public_id="pl2",
            mode="pl",
            pl_integration=PrairieLearnIntegrationFactory(active=integration_active),
        )
        with override_settings(
            DEMO_EMBED_ENABLED=True, PRAIRIELEARN_EMBED_ENABLED=pl_flag
        ):
            assert client.get("/embed/pl2/").status_code == 404

    @override_settings(DEMO_EMBED_ENABLED=True, DEBUG=False)
    def test_demo_page_has_no_mode_marker(self, client):
        response = client.get("/embed/abc123/")
        assert b"purplex-embed-mode" not in response.content

    @override_settings(DEMO_EMBED_ENABLED=True, X_FRAME_OPTIONS="DENY")
    def test_malformed_id_is_not_the_embed_page(self, client):
        """Not a slug: the embed view does not match (production's SPA
        catch-all may), and the response still forbids framing."""
        response = client.get("/embed/a.b/")
        assert b"built embed page" not in response.content
        assert response["X-Frame-Options"] == "DENY"


class TestOtherRoutesKeepTheirFramingHeaders:
    @pytest.mark.parametrize("path", ["/health/", "/api/csrf/", "/api/health/live/"])
    @override_settings(
        DEMO_EMBED_ENABLED=True,
        X_FRAME_OPTIONS="DENY",
        CONTENT_SECURITY_POLICY=SITE_POLICY,
    )
    def test_deny_framing_and_no_frame_ancestors(self, client, path):
        response = client.get(path)
        assert response["X-Frame-Options"] == "DENY"
        csp = _directives(response["Content-Security-Policy"])
        assert "frame-ancestors" not in csp
        assert csp["default-src"] == ["'self'"]

    @override_settings(DEMO_EMBED_ENABLED=False, X_FRAME_OPTIONS="DENY")
    def test_the_flag_off_404_still_denies_framing(self, client):
        response = client.get("/embed/abc123/")
        assert response["X-Frame-Options"] == "DENY"


# Runs in a fresh interpreter under the real production settings, so the
# test sees exactly the headers production sends (django-csp version
# included), not this process's development settings.
_PRODUCTION_PROBE = """
import json
from unittest.mock import patch
import django
django.setup()
from django.conf import settings
from django.core import checks
from django.test import Client

# No database in this process: /embed/abc123/ is an active embed. No
# frontend build either (CI): the built page is a stand-in.
from types import SimpleNamespace
patch(
    "purplex.embed.views.EmbedRepository.get_active_by_public_id",
    side_effect=lambda public_id: SimpleNamespace(
        mode="splice" if public_id == "splice1" else "demo"
    ),
).start()
patch(
    "purplex.embed.views.read_page", return_value="<!doctype html>"
).start()

client = Client()
result = {
    "old_csp_settings": [name for name in dir(settings) if name.startswith("CSP_")],
    "csp_check_errors": [
        e.id for e in checks.run_checks(tags=["security"]) if e.id.startswith("csp")
    ],
}
for path in [
    "/health/", "/api/csrf/", "/some/vue/route", "/embed/abc123/", "/embed/splice1/"
]:
    response = client.get(path, secure=True, HTTP_HOST="purplex.example.org")
    result[path] = {
        "status": response.status_code,
        "x_frame_options": response.get("X-Frame-Options"),
        "csp": response.get("Content-Security-Policy"),
    }
print(json.dumps(result))
"""


def _production_headers(tmp_path: Path, embed_enabled: bool) -> dict:
    env = _environment_for("production", tmp_path)
    env["DEMO_EMBED_ENABLED"] = "true" if embed_enabled else "false"
    # Production refuses the demo under the forgeable default mode.
    env["TRUSTED_PROXY_MODE"] = "cloudflare"
    result = subprocess.run(
        [sys.executable, "-c", _PRODUCTION_PROBE],
        env=env,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


class TestProductionSettings:
    def test_no_site_policy_and_only_embed_may_be_framed(self, tmp_path):
        """No site-wide CSP is sent, as before this branch (django-csp 4
        ignored the old CSP_* names): enforcing one is a separate change.
        Only /embed/ sends a policy, and only frame-ancestors."""
        headers = _production_headers(tmp_path, embed_enabled=True)
        assert headers["old_csp_settings"] == []
        assert headers["csp_check_errors"] == []

        # /some/vue/route is the SPA catch-all: 200, or 404 where the
        # frontend is not built (CI); the headers are the same either way.
        for path in ["/health/", "/api/csrf/", "/some/vue/route"]:
            assert headers[path]["status"] in (200, 404), path
            assert headers[path]["x_frame_options"] == "DENY", path
            assert headers[path]["csp"] is None, path

        embed = headers["/embed/abc123/"]
        assert embed["status"] == 200
        assert embed["x_frame_options"] is None
        assert _directives(embed["csp"]) == {"frame-ancestors": ["https:"]}

        splice = headers["/embed/splice1/"]
        assert splice["status"] == 200
        assert splice["x_frame_options"] is None
        assert _directives(splice["csp"]) == {"frame-ancestors": ["https:", "http:"]}

    def test_embed_is_404_and_denied_when_the_flag_is_off(self, tmp_path):
        embed = _production_headers(tmp_path, embed_enabled=False)["/embed/abc123/"]
        assert embed["status"] == 404
        assert embed["x_frame_options"] == "DENY"

    def test_host_helper_is_served_as_javascript(self, tmp_path):
        """nginx has no root for the SPA build, so /embed.js reaches Django,
        which must serve the built file, not the SPA's index.html."""
        dist = tmp_path / "build" / "purplex" / "client" / "dist"
        dist.mkdir(parents=True)
        (dist / "embed.js").write_text("/* host helper */")
        (dist / "index.html").write_text("<!doctype html>")
        env = _environment_for("production", tmp_path)
        env["FAKE_BASE_DIR"] = str(tmp_path / "build")
        result = subprocess.run(
            [sys.executable, "-c", _HOST_HELPER_PROBE],
            env=env,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        served = json.loads(result.stdout.strip().splitlines()[-1])
        assert served["status"] == 200
        assert served["content_type"].startswith("application/javascript")
        assert served["body"] == "/* host helper */"


# Fetches /embed.js under the real production settings and URLconf, from a
# stand-in build (CI does not build the frontend).
_HOST_HELPER_PROBE = """
import json
import os
import django
django.setup()
from django.test import Client, override_settings

with override_settings(BASE_DIR=os.environ["FAKE_BASE_DIR"]):
    response = Client().get(
        "/embed.js", secure=True, HTTP_HOST="purplex.example.org"
    )
print(json.dumps({
    "status": response.status_code,
    "content_type": response["Content-Type"],
    "body": response.content.decode(),
}))
"""


def _strip_comments(text: str) -> str:
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def _block(text: str, header: str) -> str:
    """The body of the first ``header { ... }`` block, nested blocks included."""
    start = text.index(header)
    open_brace = text.index("{", start)
    depth = 0
    for index in range(open_brace, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace + 1 : index]
    raise AssertionError(f"unbalanced block {header!r}")


def _add_headers(block: str) -> dict[str, str]:
    """Top-level ``add_header`` directives of a block (nested blocks excluded)."""
    flat, depth = [], 0
    for char in block:
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif depth == 0:
            flat.append(char)
    return dict(
        re.findall(r"add_header\s+(\S+)\s+(\"[^\"]*\"\s+always)", "".join(flat))
    )


class TestNginxConfig:
    @pytest.fixture
    def nginx_conf(self):
        return _strip_comments((NGINX_DIR / "nginx.conf").read_text())

    @pytest.fixture
    def app_conf(self):
        return _strip_comments((NGINX_DIR / "sites-available" / "app.conf").read_text())

    def _https_server(self, nginx_conf: str) -> str:
        servers = [m.start() for m in re.finditer(r"\bserver\s*\{", nginx_conf)]
        for start in servers:
            body = _block(nginx_conf[start:], "server")
            if re.search(r"listen\s+443\s+ssl", body):
                return body
        raise AssertionError("no HTTPS server block")

    def test_https_server_still_sends_sameorigin(self, nginx_conf):
        headers = _add_headers(self._https_server(nginx_conf))
        assert headers["X-Frame-Options"] == '"SAMEORIGIN" always'

    def test_embed_location_drops_only_x_frame_options(self, nginx_conf, app_conf):
        server_headers = _add_headers(self._https_server(nginx_conf))
        embed_headers = _add_headers(_block(app_conf, "location /embed/"))
        expected = {
            name: value
            for name, value in server_headers.items()
            if name != "X-Frame-Options"
        }
        assert embed_headers == expected
        assert len(expected) == 4

    def test_embed_location_proxies_with_the_client_ip(self, app_conf):
        embed = _block(app_conf, "location /embed/")
        assert re.search(r"proxy_pass\s+http://django;", embed)
        assert re.search(r"proxy_set_header\s+X-Real-IP\s+\$remote_addr;", embed)
        assert re.search(r"limit_req\s+zone=general", embed)

    def test_no_other_location_drops_x_frame_options_for_proxied_pages(self, app_conf):
        """Only /embed/ (and the non-proxied file locations) set add_header."""
        for match in re.finditer(r"location\s+([^{]+)\{", app_conf):
            name = match.group(1).strip()
            body = _block(app_conf[match.start() :], "location")
            if "proxy_pass" in body and _add_headers(body):
                assert name == "/embed/", name

    def test_every_proxied_location_overwrites_x_real_ip(self, app_conf):
        """Django trusts X-Real-IP in cloudflare mode: no location may pass a
        client-supplied one. proxy_set_header is not inherited by a location
        that sets any of its own, so each proxied location must set it."""
        for match in re.finditer(r"location\s+([^{]+)\{", app_conf):
            body = _block(app_conf[match.start() :], "location")
            own = re.sub(r"location[^{]*\{[^{}]*\}", "", body)  # drop nested
            if "proxy_pass" in own:
                assert re.search(
                    r"proxy_set_header\s+X-Real-IP\s+\$remote_addr;", own
                ), match.group(1)

    def test_upstream_connections_are_not_reused(self, nginx_conf):
        """nginx >= 1.29.7 reuses idle upstream connections by default, longer
        than gunicorn keeps them open, which turns some POSTs into 502s."""
        upstream = _block(nginx_conf, "upstream django")
        assert re.findall(r"\bkeepalive\s+([^;]+);", upstream) == ["0"]

    def test_both_nginx_images_have_the_same_tag(self):
        """Production runs the tag in config/docker/production.yml; Dependabot
        only bumps Dockerfile.nginx."""
        tags = {
            path: re.findall(r"\bnginx:([\w.-]+)", (REPO_ROOT / path).read_text())
            for path in ("Dockerfile.nginx", "config/docker/production.yml")
        }
        assert tags["Dockerfile.nginx"] == tags["config/docker/production.yml"]
        assert len(tags["Dockerfile.nginx"]) == 1

    def test_cloudflare_real_ip_include_is_enabled(self):
        raw = (NGINX_DIR / "nginx.conf").read_text()
        line = "include /etc/nginx/sites-available/cloudflare-real-ip.conf;"
        assert line in _strip_comments(raw)

    def test_real_ip_include_trusts_cloudflare_and_the_host_proxy_only(self):
        """CF-Connecting-IP is believed from Cloudflare's ranges and from the
        host nginx in front of the container (one private range), which
        overwrites the header with the address it settled on."""
        conf = _strip_comments(
            (NGINX_DIR / "sites-available" / "cloudflare-real-ip.conf").read_text()
        )
        assert re.findall(r"real_ip_header\s+(\S+);", conf) == ["CF-Connecting-IP"]
        ranges = re.findall(r"set_real_ip_from\s+(\S+);", conf)
        assert "173.245.48.0/20" in ranges
        assert "2400:cb00::/32" in ranges
        private = [r for r in ranges if ipaddress.ip_network(r).is_private]
        assert private == ["172.16.0.0/12"]
        assert len(ranges) == 23
        assert "real_ip_recursive" not in conf
