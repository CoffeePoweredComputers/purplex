"""A fake LTI 1.3 platform for the backend tests.

It signs id_tokens with its own key and answers the requests Purplex sends it
(``lti_http.transport``), so a test drives a whole launch without a network. It
gives access tokens and takes scores as strictly as a real platform would.
Use it through the ``lti_platform`` fixture (tests/conftest.py).
"""

import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from urllib.parse import parse_qs, parse_qsl, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from rest_framework.test import APIClient

from purplex.embed.services import lti_keys, token_service
from purplex.embed.services.lti_http import PlatformResponse
from purplex.users_app.repositories import UserRepository
from tests.factories import LtiDeploymentFactory, LtiEmbedFactory

TOOL_URL = "https://purplex.example.org"
# Made for this test run only.
TOOL_PEM = lti_keys.generate_private_key()

CLAIM = "https://purl.imsglobal.org/spec/lti/claim/"
AGS_CLAIM = "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint"
SCORE_SCOPE = "https://purl.imsglobal.org/spec/lti-ags/scope/score"
MEMBERSHIP = "http://purl.imsglobal.org/vocab/lis/v2/membership"
LEARNER = f"{MEMBERSHIP}#Learner"
INSTRUCTOR = f"{MEMBERSHIP}#Instructor"
COLUMN_URL = "https://canvas.example.edu/api/lti/courses/1/line_items/2"
LOGIN_URL = "/embed/lti/login/"
LAUNCH_URL = "/embed/lti/launch/"
SESSION_URL = "/api/embed/session/"
JWKS_URL = "/embed/lti/jwks/"


@cache
def rsa_key(name: str, bits: int = 2048) -> rsa.RSAPrivateKey:
    """An RSA key by name, made once per test run."""
    return rsa.generate_private_key(public_exponent=65537, key_size=bits)


def public_jwk(kid: str, key: rsa.RSAPrivateKey, **extra) -> dict:
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return {
        "kty": "RSA",
        "n": jwk["n"],
        "e": jwk["e"],
        "kid": kid,
        "alg": "RS256",
        "use": "sig",
        **extra,
    }


class Login:
    """What the login page tells the browser."""

    def __init__(self, response):
        self.response = response
        html = response.content.decode()

        def data(name: str) -> str:
            from html import unescape

            return unescape(html.split(f'data-{name}="', 1)[1].split('"', 1)[0])

        self.authorize_url = data("authorize-url")
        self.platform_origin = data("platform-origin")
        self.storage_target = data("storage-target")
        self.storage_key = data("storage-key")
        self.state = data("state")
        self.query = {
            name: values[0]
            for name, values in parse_qs(urlsplit(self.authorize_url).query).items()
        }
        self.nonce = self.query["nonce"]
        name, value = response["Set-Cookie"].split(";", 1)[0].split("=", 1)
        self.cookie = {name: value}


@dataclass(frozen=True)
class SentScore:
    """A score the platform was sent, taken or not."""

    url: str
    body: dict

    @property
    def given(self) -> int:
        return self.body["scoreGiven"]


def answer(status: int, body="") -> PlatformResponse:
    text = body if isinstance(body, str) else json.dumps(body)
    return PlatformResponse(status, text.encode())


class FakePlatform:
    def __init__(self):
        self.deployment = LtiDeploymentFactory()
        self.registration = self.deployment.registration
        # The keys it publishes, by key ID; tests rotate them.
        self.keys = {"key-1": rsa_key("platform-1")}
        # Every request Purplex sent, as (method, url).
        self.requests: list[tuple[str, str]] = []
        # Set to answer (or raise) something else for the key set.
        self.key_set_answer = None
        # What it answers the next requests for a token, and the next scores,
        # with; when it runs out they are granted and taken.
        self.token_answers: list[PlatformResponse | Exception] = []
        self.score_answers: list[PlatformResponse | Exception] = []
        self.access_tokens: list[str] = []
        self.token_lifetime = 3600
        self.scores: list[SentScore] = []
        # When the last score taken is dated, by column and person.
        self.last_taken: dict[tuple[str, str], datetime] = {}
        # Called with every score before it is answered.
        self.on_score = lambda score: None

    def transport(self, method, url, *, headers, data):
        """Stands in for ``lti_http.transport``."""
        self.requests.append((method, url))
        if url == self.registration.key_set_url:
            assert method == "GET"
            return self._key_set()
        if url == self.registration.auth_token_url:
            assert method == "POST"
            return self._access_token(data)
        if urlsplit(url).path.endswith("/scores"):
            assert method == "POST"
            return self._score(url, headers, data)
        raise AssertionError(f"unexpected request: {url}")

    def _key_set(self):
        if isinstance(self.key_set_answer, Exception):
            raise self.key_set_answer
        if self.key_set_answer is not None:
            return self.key_set_answer
        keys = [public_jwk(kid, key) for kid, key in self.keys.items()]
        return answer(200, {"keys": keys})

    def _access_token(self, form):
        """The client-credentials grant: the assertion must be signed with
        the key Purplex publishes, for this address and this client."""
        assert form["grant_type"] == "client_credentials"
        assert form["client_assertion_type"] == (
            "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
        )
        assertion = form["client_assertion"]
        published = {
            jwk["kid"]: jwk for jwk in APIClient().get(JWKS_URL).json()["keys"]
        }
        claims = jwt.decode(
            assertion,
            jwt.PyJWK.from_dict(published[jwt.get_unverified_header(assertion)["kid"]]),
            algorithms=["RS256"],
            audience=self.registration.auth_token_url,
            issuer=self.registration.client_id,
            options={"require": ["iss", "sub", "aud", "iat", "exp", "jti"]},
        )
        assert claims["sub"] == self.registration.client_id
        if self.token_answers:
            return self._next(self.token_answers)
        self.access_tokens.append(f"access-{secrets.token_hex(8)}")
        return answer(
            200,
            {
                "access_token": self.access_tokens[-1],
                "token_type": "Bearer",
                "expires_in": self.token_lifetime,
                "scope": form["scope"],
            },
        )

    def _score(self, url, headers, data):
        assert headers["Content-Type"] == "application/vnd.ims.lis.v1.score+json"
        if headers["Authorization"] != f"Bearer {(self.access_tokens or [''])[-1]}":
            return answer(401, {"errors": {"message": "Invalid access token"}})
        score = SentScore(url, json.loads(data))
        self.scores.append(score)
        self.on_score(score)
        if self.score_answers:
            return self._next(self.score_answers)
        moment = datetime.fromisoformat(score.body["timestamp"])
        replaced = self.last_taken.get((url, score.body["userId"]))
        assert replaced is None or moment > replaced, "older than what it replaces"
        self.last_taken[url, score.body["userId"]] = moment
        return answer(204)

    @staticmethod
    def _next(answers):
        given = answers.pop(0)
        if isinstance(given, Exception):
            raise given
        return given

    def embed(self, **fields):
        """An LTI embed of this platform."""
        return LtiEmbedFactory(lti_registration=self.registration, **fields)

    def claims(self, embed, nonce: str, /, **changes) -> dict:
        """The claims of a learner's launch of ``embed``.

        ``changes`` replace claims (LTI ones by their short name, such as
        ``roles`` or ``target_link_uri``); None leaves one out.
        """
        now = int(time.time())
        claims = {
            "iss": self.registration.issuer,
            "aud": self.registration.client_id,
            "sub": "sub-ada",
            "iat": now,
            "exp": now + 300,
            "nonce": nonce,
            f"{CLAIM}message_type": "LtiResourceLinkRequest",
            f"{CLAIM}version": "1.3.0",
            f"{CLAIM}deployment_id": self.deployment.deployment_id,
            f"{CLAIM}target_link_uri": f"{TOOL_URL}/embed/{embed.public_id}/",
            f"{CLAIM}resource_link": {"id": "link-1"},
            f"{CLAIM}roles": [LEARNER],
            f"{CLAIM}tool_platform": {"product_family_code": "canvas"},
            AGS_CLAIM: {"scope": [SCORE_SCOPE], "lineitem": COLUMN_URL},
        }
        for name, value in changes.items():
            name = AGS_CLAIM if name == "ags" else name
            name = f"{CLAIM}{name}" if f"{CLAIM}{name}" in claims else name
            if value is None:
                claims.pop(name, None)
            else:
                claims[name] = value
        return claims

    def sign(self, claims: dict, *, kid="key-1", key=None, algorithm="RS256") -> str:
        return jwt.encode(
            claims,
            key or self.keys[kid],
            algorithm=algorithm,
            headers={"kid": kid} if kid else None,
        )

    def login(self, client=None, *, method="post", **params) -> Login:
        """Send the platform's login request; the parsed login page."""
        response = self.login_response(client, method=method, **params)
        assert response.status_code == 200, response.content
        return Login(response)

    def login_response(self, client=None, *, method="post", **params):
        fields = {
            "iss": self.registration.issuer,
            "client_id": self.registration.client_id,
            "login_hint": "hint",
            "lti_message_hint": "message-hint",
            "target_link_uri": f"{TOOL_URL}/embed/",
            "lti_storage_target": "post_message_forwarding",
            **params,
        }
        fields = {name: value for name, value in fields.items() if value is not None}
        return getattr(client or APIClient(), method)(LOGIN_URL, fields)

    def post_launch(self, login: Login, id_token: str, *, client=None):
        """Post the id_token back, as the browser does."""
        return (client or APIClient()).post(
            LAUNCH_URL, {"state": login.state, "id_token": id_token}
        )

    def launch(self, embed, **changes):
        """One whole launch: (login, the launch response)."""
        login = self.login()
        id_token = self.sign(self.claims(embed, login.nonce, **changes))
        return login, self.post_launch(login, id_token)

    def start(self, embed, *, language=None, **changes):
        """A launch and its session request, with the state the platform's
        storage kept: the session response."""
        login, response = self.launch(embed, **changes)
        assert response.status_code == 303, response.content
        body = {
            "public_id": embed.public_id,
            "launch": fragment(response)["lti"],
            "state": login.state,
            "language": language,
        }
        return APIClient().post(SESSION_URL, body, format="json")

    def visitor(self, embed, **changes):
        """A verified visitor of ``embed``: (user, token)."""
        session = self.start(embed, **changes)
        assert session.status_code == 201, session.data
        claims = token_service.decode(session.data["token"])
        user = UserRepository.get_with_profile(int(claims["sub"]))
        return user, session.data["token"]


def fragment(response) -> dict[str, str]:
    """What the launch passes to the embed page after the ``#``."""
    return dict(parse_qsl(urlsplit(response["Location"]).fragment))
