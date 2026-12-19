"""Client IP per TRUSTED_PROXY_MODE, including forged headers."""

import subprocess
import sys
from unittest.mock import Mock

import pytest
from django.test import RequestFactory, override_settings

from purplex.users_app.services.rate_limit_service import RateLimitService
from purplex.users_app.utils import request_helpers
from purplex.users_app.utils.request_helpers import get_client_ip
from tests.unit.test_settings_hygiene import REPO_ROOT, _environment_for

pytestmark = pytest.mark.unit

NGINX = "172.18.0.5"  # what Django sees as REMOTE_ADDR behind nginx
CLIENT = "203.0.113.7"
FORGED = "198.51.100.66"


def _request(**headers):
    meta = {"REMOTE_ADDR": NGINX}
    meta.update(headers)
    return RequestFactory().get("/", **meta)


class TestXForwardedForMode:
    """The behaviour before the setting existed, kept as the default."""

    @pytest.fixture(autouse=True)
    def _mode(self, settings):
        settings.TRUSTED_PROXY_MODE = "x-forwarded-for"

    def test_first_forwarded_entry(self):
        request = _request(HTTP_X_FORWARDED_FOR=f"{CLIENT}, 10.0.0.1")
        assert get_client_ip(request) == CLIENT

    def test_a_client_can_forge_it(self):
        request = _request(HTTP_X_FORWARDED_FOR=f"{FORGED}, {CLIENT}")
        assert get_client_ip(request) == FORGED

    def test_remote_addr_without_header(self):
        assert get_client_ip(_request()) == NGINX

    def test_is_the_default(self):
        from purplex.settings import base

        assert base.TRUSTED_PROXY_MODE == "x-forwarded-for"


class TestNoneMode:
    @pytest.fixture(autouse=True)
    def _mode(self, settings):
        settings.TRUSTED_PROXY_MODE = "none"

    def test_ignores_every_forwarded_header(self):
        request = _request(
            HTTP_X_FORWARDED_FOR=FORGED,
            HTTP_X_REAL_IP=FORGED,
            HTTP_CF_CONNECTING_IP=FORGED,
        )
        assert get_client_ip(request) == NGINX

    def test_default_when_no_address(self):
        request = RequestFactory().get("/")
        del request.META["REMOTE_ADDR"]
        assert get_client_ip(request, default="unknown") == "unknown"


class TestCloudflareMode:
    @pytest.fixture(autouse=True)
    def _mode(self, settings):
        settings.TRUSTED_PROXY_MODE = "cloudflare"

    @pytest.fixture(autouse=True)
    def _reset_warning(self, monkeypatch):
        monkeypatch.setattr(request_helpers, "_warned_cloudflare_mismatch", False)

    @pytest.fixture
    def warnings_log(self, monkeypatch):
        warning = Mock()
        monkeypatch.setattr(request_helpers.logger, "warning", warning)
        return warning

    def test_cf_connecting_ip_accepted_by_nginx(self):
        """nginx's real_ip accepted the header: X-Real-IP equals it."""
        request = _request(
            HTTP_CF_CONNECTING_IP=CLIENT,
            HTTP_X_REAL_IP=CLIENT,
            HTTP_X_FORWARDED_FOR=f"{FORGED}, {CLIENT}, 162.158.1.1",
        )
        assert get_client_ip(request) == CLIENT

    def test_forged_cf_connecting_ip_from_a_non_cloudflare_peer(self, warnings_log):
        """nginx ignored the header: X-Real-IP is the sender's own address."""
        request = _request(HTTP_CF_CONNECTING_IP=FORGED, HTTP_X_REAL_IP=CLIENT)
        assert get_client_ip(request) == CLIENT
        assert warnings_log.call_count == 1

    def test_mismatch_is_logged_once(self, warnings_log):
        for _ in range(3):
            get_client_ip(_request(HTTP_CF_CONNECTING_IP=FORGED, HTTP_X_REAL_IP=CLIENT))
        assert warnings_log.call_count == 1
        assert "differs from X-Real-IP" in warnings_log.call_args.args[0]

    def test_forged_x_forwarded_for_is_ignored(self):
        request = _request(HTTP_X_FORWARDED_FOR=FORGED, HTTP_X_REAL_IP=CLIENT)
        assert get_client_ip(request) == CLIENT

    def test_cf_header_alone_is_not_trusted(self):
        """No X-Real-IP: the request did not come through nginx."""
        request = _request(HTTP_CF_CONNECTING_IP=FORGED)
        assert get_client_ip(request) == NGINX

    def test_ipv6_compared_in_canonical_form(self):
        request = _request(
            HTTP_CF_CONNECTING_IP="2001:DB8:0:0::1",
            HTTP_X_REAL_IP="2001:db8::1",
        )
        assert get_client_ip(request) == "2001:db8::1"

    @pytest.mark.parametrize("bad", ["not-an-ip", "1.2.3.4, 5.6.7.8", ""])
    def test_malformed_x_real_ip_falls_back_to_remote_addr(self, bad):
        request = _request(HTTP_X_REAL_IP=bad, HTTP_CF_CONNECTING_IP=CLIENT)
        assert get_client_ip(request) == NGINX


class TestRateLimitServiceUsesTheSameRules:
    @override_settings(TRUSTED_PROXY_MODE="none")
    def test_delegates(self):
        request = _request(HTTP_X_FORWARDED_FOR=FORGED)
        assert RateLimitService.get_client_ip(request) == NGINX

    @override_settings(TRUSTED_PROXY_MODE="none")
    def test_unknown_when_no_address(self):
        request = RequestFactory().get("/")
        del request.META["REMOTE_ADDR"]
        assert RateLimitService.get_client_ip(request) == "unknown"


class TestSettingValidation:
    def test_unknown_mode_refuses_to_start(self, tmp_path):
        env = _environment_for("development", tmp_path)
        env["TRUSTED_PROXY_MODE"] = "cloudfare"
        result = subprocess.run(
            [sys.executable, "-c", "import purplex.settings"],
            env=env,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode != 0
        assert "TRUSTED_PROXY_MODE must be" in result.stderr

    @pytest.mark.parametrize(
        ("mode", "starts"),
        [("x-forwarded-for", False), ("cloudflare", True), ("none", True)],
    )
    def test_production_demo_refuses_a_forgeable_client_ip(
        self, tmp_path, mode, starts
    ):
        """The demo's per-IP caps cannot hold when any client can forge its IP."""
        env = _environment_for("production", tmp_path)
        env["DEMO_EMBED_ENABLED"] = "true"
        env["TRUSTED_PROXY_MODE"] = mode
        result = subprocess.run(
            [sys.executable, "-c", "import purplex.settings"],
            env=env,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert (result.returncode == 0) is starts, result.stderr
        if not starts:
            assert "DEMO_EMBED_ENABLED requires TRUSTED_PROXY_MODE" in result.stderr

    def test_production_without_the_demo_keeps_the_default_mode(self, tmp_path):
        env = _environment_for("production", tmp_path)
        env["DEMO_EMBED_ENABLED"] = "false"
        result = subprocess.run(
            [sys.executable, "-c", "import purplex.settings"],
            env=env,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
