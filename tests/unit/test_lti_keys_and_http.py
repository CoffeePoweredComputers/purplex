"""Purplex's LTI key, its requests to a platform, and the production settings
of LTI embeds."""

import gzip
import json
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import jwt
import pytest
import requests
from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError, call_command
from sentry_sdk.utils import current_stacktrace, event_from_exception

from purplex.embed.services import lti_ags, lti_http, lti_keys
from purplex.embed.services.lti_http import PlatformAddressRefused, PlatformUnavailable
from purplex.utils.sentry_privacy import without_launch_secrets
from tests.factories import LtiRegistrationFactory
from tests.lti_platform import TOOL_PEM
from tests.unit.test_settings_hygiene import REPO_ROOT, _environment_for

pytestmark = pytest.mark.unit


class TestKey:
    def test_the_thumbprint_of_rfc_7638(self):
        """The example of the RFC, section 3.1."""
        modulus = (
            "0vx7agoebGcQSuuPiLJXZptN9nndrQmbXEps2aiAFbWhM78LhWx4cbbfAAtVT86zwu1RK7"  # pragma: allowlist secret
            "aPFFxuhDR1L6tSoc_BJECPebWKRXjBZCiFV4n3oknjhMstn64tZ_2W-5JsGY4Hc5n9yBXAr"  # pragma: allowlist secret
            "wl93lqt7_RN5w6Cf0h4QyQ5v-65YGjQR0_FDW2QvzqY368QQMicAtaSqzs8KJZgnYb9c7d0"  # pragma: allowlist secret
            "zgdAZHzu6qMQvRL5hajrn1n91CbOpbISD08qNLyrdkt-bFTWhAI4vMQFh6WeZu0fM4lFd2N"  # pragma: allowlist secret
            "cRwr3XPksINHaQ-G_xBniIqbw0Ls1jF44-csFCur-kEgU8awapJzKnqDKgw"  # pragma: allowlist secret
        )
        jwk = {
            "kty": "RSA",
            "n": modulus,
            "e": "AQAB",
            "alg": "RS256",
            "kid": "2011-04-29",
        }
        expected = (
            "NzbLsXh8uDCcd-6MNwXF4W_7noWXFZAfHkxZsRGC9Xs"  # pragma: allowlist secret
        )
        assert lti_keys.thumbprint(jwk) == expected

    @pytest.mark.parametrize(
        "as_written",
        [
            TOOL_PEM,
            TOOL_PEM.strip().replace("\n", "\\n"),
            "'" + TOOL_PEM.strip().replace("\n", "\\n") + "'",
        ],
        # Named: the key differs in every process, and test names must not.
        ids=["pem", "one line", "quoted"],
    )
    def test_the_published_key_checks_what_the_private_one_signs(
        self, settings, as_written
    ):
        settings.LTI_TOOL_PRIVATE_KEY = as_written
        key = lti_keys.tool_key()
        (published,) = lti_keys.jwks()["keys"]
        assert published["kid"] == key.kid == lti_keys.thumbprint(published)
        signed = jwt.encode({"a": 1}, key.private_key, algorithm=lti_keys.ALGORITHM)
        assert jwt.decode(
            signed, jwt.PyJWK.from_dict(published), algorithms=["RS256"]
        ) == {"a": 1}

    def test_nothing_private_is_published(self, settings):
        settings.LTI_TOOL_PRIVATE_KEY = TOOL_PEM
        (published,) = lti_keys.jwks()["keys"]
        assert not published.keys() & {"d", "p", "q", "dp", "dq", "qi", "k"}

    def test_no_key_publishes_an_empty_set(self, settings):
        settings.LTI_TOOL_PRIVATE_KEY = ""
        assert lti_keys.tool_key() is None
        assert lti_keys.jwks() == {"keys": []}

    @pytest.mark.parametrize(
        "value", ["junk", TOOL_PEM[:200]], ids=["junk", "cut short"]
    )
    def test_an_unusable_key_is_an_error_that_does_not_repeat_it(self, settings, value):
        settings.LTI_TOOL_PRIVATE_KEY = value
        with pytest.raises(ImproperlyConfigured) as error:
            lti_keys.tool_key()
        assert value not in str(error.value)


class TestGenerateCommand:
    def test_writes_a_private_file_that_works_as_the_setting(
        self, tmp_path, settings, capsys
    ):
        path = tmp_path / "lti.env"
        call_command("lti_generate_key", str(path))
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        name, _, value = path.read_text().strip().partition("=")
        assert name == "LTI_TOOL_PRIVATE_KEY"
        settings.LTI_TOOL_PRIVATE_KEY = value
        printed = capsys.readouterr().out
        assert lti_keys.tool_key().kid in printed
        assert "PRIVATE KEY" not in printed

    def test_never_overwrites(self, tmp_path):
        path = tmp_path / "lti.env"
        path.write_text("keep me")
        with pytest.raises(CommandError):
            call_command("lti_generate_key", str(path))
        assert path.read_text() == "keep me"


@pytest.mark.django_db
class TestRequests:
    """``lti_http.request``: only to the platform, bounded, no redirects."""

    @pytest.fixture
    def sent(self, monkeypatch):
        """The requests that got past the address check."""
        sent = []

        def transport(method, url, *, headers, data):
            sent.append(url)
            return lti_http.PlatformResponse(200, b"{}")

        monkeypatch.setattr(lti_http, "transport", transport)
        return sent

    @pytest.mark.parametrize(
        "url",
        [
            "https://sso.example.edu/login/oauth2/token",
            "https://canvas.example.edu/api/lti/courses/1/line_items/2/scores",
            "https://CANVAS.example.edu/api/lti/courses/1/line_items/2/scores",
        ],
    )
    def test_the_platforms_own_addresses(self, sent, url):
        lti_http.request(LtiRegistrationFactory(), "GET", url)
        assert sent == [url]

    @pytest.mark.parametrize(
        "url",
        [
            "https://evil.example/token",
            "https://canvas.example.edu.evil.example/",
            "https://canvas.example.edu:8443/",
            "https://canvas.example.edu@evil.example/",
            "https://user:pw@canvas.example.edu/",  # pragma: allowlist secret
            "http://canvas.example.edu/",
            "http://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
            "//canvas.example.edu/",
            "/relative",
            "https://[bad",
            "",
        ],
    )
    def test_any_other_address_is_refused_before_anything_is_sent(self, sent, url):
        with pytest.raises(PlatformAddressRefused):
            lti_http.request(LtiRegistrationFactory(), "GET", url)
        assert sent == []

    def test_http_only_when_allowed(self, sent, settings):
        registration = LtiRegistrationFactory(key_set_url="http://127.0.0.1:9001/jwks")
        with pytest.raises(PlatformAddressRefused):
            lti_http.request(registration, "GET", registration.key_set_url)
        settings.LTI_ALLOW_HTTP_PLATFORMS = True
        lti_http.request(registration, "GET", registration.key_set_url)
        assert sent == [registration.key_set_url]

    def _answer(self, monkeypatch, chunks=(), error=None):
        """Make ``requests`` answer; the arguments it was called with."""
        calls = []

        class Answer(SimpleNamespace):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def request(method, url, **options):
            calls.append(options)
            if error:
                raise error
            arrived = iter(chunks)
            raw = SimpleNamespace(read1=lambda *_, **__: next(arrived, b""))
            return Answer(status_code=302, raw=raw)

        monkeypatch.setattr(requests, "request", request)
        return calls

    def _get(self):
        registration = LtiRegistrationFactory()
        return lti_http.request(registration, "GET", registration.key_set_url)

    def test_timeouts_and_no_redirects(self, monkeypatch):
        calls = self._answer(monkeypatch, [b"{", b"}"])
        response = self._get()
        assert (response.status, response.json()) == (302, {})
        assert calls[0]["allow_redirects"] is False
        assert calls[0]["timeout"] == (5, 10)

    def test_a_huge_answer_is_cut_off(self, monkeypatch):
        self._answer(monkeypatch, (b"x" * 65536 for _ in range(1000)))
        with pytest.raises(PlatformUnavailable, match="too large"):
            self._get()

    @pytest.fixture
    def serve(self, settings):
        """Have a real server send these pieces, with a pause before each;
        returns a registration whose key set is there."""
        settings.LTI_ALLOW_HTTP_PLATFORMS = True
        server = socket.create_server(("127.0.0.1", 0))

        def start(pieces, pause=0.0):
            def answer():
                connection, _ = server.accept()
                connection.recv(65536)
                try:
                    for piece in pieces:
                        time.sleep(pause)
                        connection.sendall(piece)
                except OSError:
                    pass  # The client gave up.
                connection.close()

            threading.Thread(target=answer, daemon=True).start()
            url = f"http://127.0.0.1:{server.getsockname()[1]}/jwks"
            return LtiRegistrationFactory(key_set_url=url)

        yield start
        server.close()

    @pytest.mark.parametrize(
        ("headers", "body"),
        [
            (b"Content-Length: 11\r\n", [b'{"keys"', b": []}"]),
            (b"", [b'{"keys"', b": []}"]),
            (
                b"Transfer-Encoding: chunked\r\n",
                [b'7\r\n{"keys"\r\n', b"5\r\n: []}\r\n", b"0\r\n\r\n"],
            ),
            (b"Content-Encoding: gzip\r\n", [gzip.compress(b'{"keys": []}')]),
        ],
        ids=["length", "until closed", "chunked", "gzip"],
    )
    def test_a_whole_answer(self, serve, headers, body):
        if headers.startswith(b"Content-Length"):
            headers = b"Content-Length: %d\r\n" % sum(map(len, body))
        registration = serve([b"HTTP/1.1 200 OK\r\n" + headers + b"\r\n", *body], 0.01)
        response = lti_http.request(registration, "GET", registration.key_set_url)
        assert (response.status, response.json()) == (200, {"keys": []})

    def test_an_answer_that_ends_early(self, serve):
        registration = serve([b"HTTP/1.1 200 OK\r\nContent-Length: 99\r\n\r\n", b"{"])
        with pytest.raises(PlatformUnavailable):
            lti_http.request(registration, "GET", registration.key_set_url)

    def test_an_answer_that_drips_in_is_not_waited_for(self, serve, monkeypatch):
        monkeypatch.setattr(lti_http, "TOTAL_TIMEOUT_SECONDS", 0.3)
        head = b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n"
        registration = serve([head] + [b" "] * 100, pause=0.05)
        started = time.monotonic()
        with pytest.raises(PlatformUnavailable, match="takes too long"):
            lti_http.request(registration, "GET", registration.key_set_url)
        assert time.monotonic() - started < 3

    def test_a_connection_error_does_not_repeat_the_address(self, monkeypatch):
        error = requests.ConnectTimeout("https://sso.example.edu/?secret=1")
        self._answer(monkeypatch, error=error)
        with pytest.raises(PlatformUnavailable) as raised:
            self._get()
        assert str(raised.value) == "ConnectTimeout"


class TestProductionSettings:
    """Production refuses to start with a half-configured LTI tool."""

    def _start(self, tmp_path, **env):
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "from django.conf import settings; print(settings.LTI_EMBED_ENABLED)",
            ],
            env={**_environment_for("production", tmp_path), **env},
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )

    GOOD = {
        "LTI_EMBED_ENABLED": "true",
        "LTI_TOOL_BASE_URL": "https://purplex.example.org/",
        "LTI_TOOL_PRIVATE_KEY": TOOL_PEM,
    }

    def test_complete(self, tmp_path):
        result = self._start(tmp_path, **self.GOOD)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip().endswith("True")

    @pytest.mark.parametrize(
        ("change", "message"),
        [
            ({"LTI_TOOL_PRIVATE_KEY": ""}, "LTI_TOOL_PRIVATE_KEY"),
            ({"LTI_TOOL_BASE_URL": ""}, "LTI_TOOL_BASE_URL"),
            ({"LTI_TOOL_BASE_URL": "http://purplex.example.org"}, "https"),
            ({"LTI_ALLOW_HTTP_PLATFORMS": "true"}, "LTI_ALLOW_HTTP_PLATFORMS"),
        ],
    )
    def test_incomplete(self, tmp_path, change, message):
        result = self._start(tmp_path, **{**self.GOOD, **change})
        assert result.returncode != 0
        assert message in result.stderr
        assert "PRIVATE KEY" not in result.stderr

    def test_off_needs_nothing(self, tmp_path):
        assert self._start(tmp_path).returncode == 0


class TestSentry:
    def test_a_launch_request_is_reported_without_its_body(self):
        for path in ("/embed/lti/launch/", "/embed/lti/login/", "/api/embed/session/"):
            event = {
                "request": {
                    "url": f"https://purplex.example.org{path}",
                    "method": "POST",
                    "data": {"id_token": "secret", "launch": "secret"},
                    "query_string": "login_hint=secret",
                }
            }
            assert "secret" not in json.dumps(without_launch_secrets(event))
            assert event["request"]["method"] == "POST"

    @staticmethod
    def _crash(path):
        """``(event, credential)``: the event of an exception as the Sentry
        SDK builds it, with a credential in the variables of its frames."""
        # Not a literal: an event quotes the source lines of its frames.
        credential = secrets.token_hex()

        def view(data):
            raise ValueError("database gone")

        try:
            view({"launch": credential, "state": credential})
        except ValueError:
            event, _ = event_from_exception(sys.exc_info())
        # What attach_stacktrace adds to a logged message.
        event["threads"] = {"values": [{"stacktrace": current_stacktrace()}]}
        event["request"] = {"url": f"https://purplex.example.org{path}", "data": "x"}
        return event, credential

    @pytest.mark.parametrize("path", ["/embed/lti/launch/", "/api/embed/session/"])
    def test_a_crash_of_a_launch_request_is_reported_without_its_variables(self, path):
        event, credential = self._crash(path)
        assert credential in str(event["exception"])
        assert credential in str(event["threads"])
        cleaned = without_launch_secrets(event)
        assert credential not in str(cleaned)
        # What is needed to find the error is still there.
        (error,) = cleaned["exception"]["values"]
        assert error["value"] == "database gone"
        assert error["stacktrace"]["frames"][-1]["function"] == "view"

    def test_a_crash_while_talking_to_a_platform_is_reported_without_variables(
        self, settings, monkeypatch
    ):
        """In a worker, so without a request to go by."""
        settings.LTI_TOOL_PRIVATE_KEY = TOOL_PEM
        sent = []

        def broken(method, url, *, headers, data):
            sent.append(data["client_assertion"])
            raise RuntimeError("a bug")

        monkeypatch.setattr(lti_http, "transport", broken)
        try:
            lti_ags.request_access_token(LtiRegistrationFactory.build(id=1))
        except RuntimeError:
            event, _ = event_from_exception(sys.exc_info())
        signature = sent[0].rsplit(".", 1)[1][:20]
        assert signature in str(event)
        cleaned = without_launch_secrets(event)
        assert signature not in str(cleaned)
        (error,) = cleaned["exception"]["values"]
        assert error["value"] == "a bug"

    def test_other_events_are_left_alone(self):
        event, credential = self._crash("/api/submit/")
        cleaned = without_launch_secrets(event)
        assert cleaned["request"]["data"] == "x"
        assert credential in str(cleaned["exception"])
        assert without_launch_secrets({"message": "x"}) == {"message": "x"}
