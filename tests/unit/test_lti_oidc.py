"""LTI 1.3 token checks: the login state, the platform's key set and the
id_token (purplex/embed/services/lti_oidc.py)."""

import base64
import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import jwt
import pytest

from purplex.embed.services import lti_http, lti_oidc
from purplex.embed.services.lti_http import PlatformResponse
from purplex.embed.services.lti_oidc import LaunchError
from tests.lti_platform import AGS_CLAIM, CLAIM, public_jwk, rsa_key
from tests.unit.test_settings_hygiene import PLACEHOLDER_CREDENTIAL

pytestmark = [pytest.mark.unit, pytest.mark.django_db]

NONCE = "the-nonce"


@pytest.fixture
def embed(lti_platform):
    return lti_platform.embed()


def verify(platform, id_token, nonce=NONCE):
    return lti_oidc.verify_id_token(platform.registration, id_token, nonce)


def refusal(platform, id_token, nonce=NONCE) -> str:
    """The reason code the token is refused with."""
    with pytest.raises(LaunchError) as error:
        verify(platform, id_token, nonce)
    return error.value.reason


class TestState:
    def test_round_trip(self):
        state, nonce = lti_oidc.mint_state(7, "frame")
        assert lti_oidc.read_state(state) == lti_oidc.LoginState(7, nonce, "frame")

    @pytest.mark.parametrize("value", [None, "", 5, "junk", "a.b.c"])
    def test_malformed(self, value):
        with pytest.raises(LaunchError) as error:
            lti_oidc.read_state(value)
        assert (error.value.reason, error.value.registration_id) == ("state", None)

    def test_expired_still_says_whose_it_was(self):
        """Its signature is ours, so the platform's page may frame the error."""
        with patch.object(lti_oidc, "STATE_TTL_SECONDS", -1):
            state, _ = lti_oidc.mint_state(7)
        with pytest.raises(LaunchError) as error:
            lti_oidc.read_state(state)
        assert error.value.reason == "state_expired"
        assert error.value.registration_id == 7

    def test_signed_with_another_key(self, settings):
        state, _ = lti_oidc.mint_state(7)
        settings.EMBED_TOKEN_SECRET = PLACEHOLDER_CREDENTIAL
        with pytest.raises(LaunchError):
            lti_oidc.read_state(state)

    def test_a_visitor_token_is_not_a_state(self):
        from purplex.embed.services import token_service

        with pytest.raises(LaunchError):
            lti_oidc.read_state(token_service.mint(1, "abc", {"problem": "x"}))


class TestVerify:
    def test_a_good_launch(self, lti_platform, embed):
        claims = lti_platform.claims(
            embed, NONCE, name="Ada", email="ada@example.edu", custom={"x": 1}
        )
        launch = verify(lti_platform, lti_platform.sign(claims))
        assert launch.sub == "sub-ada"
        assert launch.deployment_id == lti_platform.deployment.deployment_id
        assert launch.resource_link_id == "link-1"
        assert launch.target_link_uri == claims[f"{CLAIM}target_link_uri"]
        assert launch.roles == claims[f"{CLAIM}roles"]
        assert (launch.name, launch.email) == ("Ada", "ada@example.edu")
        assert launch.lineitem_url == claims[AGS_CLAIM]["lineitem"]
        assert launch.ags_scopes == claims[AGS_CLAIM]["scope"]
        assert int(launch.issued_at.timestamp()) == claims["iat"]

    @pytest.mark.parametrize(
        ("changes", "reason"),
        [
            ({"iss": "https://evil.example"}, "iss"),
            ({"aud": "another-tool"}, "aud"),
            ({"aud": ["another-tool"]}, "aud"),
            ({"azp": "another-tool"}, "azp"),
            ({"exp": 1}, "expired"),
            ({"iat": int(time.time()) + 3600}, "not_yet_valid"),
            ({"nbf": int(time.time()) + 3600}, "not_yet_valid"),
            ({"iss": None}, "claims"),
            ({"aud": None}, "claims"),
            ({"exp": None}, "claims"),
            ({"iat": None}, "claims"),
            ({"sub": None}, "claims"),
            ({"nonce": None}, "claims"),
            ({"nonce": "another"}, "nonce"),
            ({"nonce": ["the-nonce"]}, "nonce"),
            ({"version": "1.1"}, "version"),
            ({"version": None}, "version"),
            ({"message_type": "LtiDeepLinkingRequest"}, "message_type"),
            ({"message_type": None}, "message_type"),
            ({"deployment_id": None}, "deployment"),
            ({"deployment_id": "x" * 256}, "deployment"),
            ({"resource_link": None}, "resource_link"),
            ({"resource_link": "link-1"}, "resource_link"),
            ({"resource_link": {"id": ""}}, "resource_link"),
            ({"sub": "x" * 256}, "sub"),
            ({"sub": "a\x00b"}, "sub"),
            ({"sub": ""}, "sub"),
        ],
    )
    def test_refused(self, lti_platform, embed, changes, reason):
        claims = lti_platform.claims(embed, NONCE, **changes)
        assert refusal(lti_platform, lti_platform.sign(claims)) == reason

    def test_several_audiences_need_the_authorized_party(self, lti_platform, embed):
        client = lti_platform.registration.client_id
        claims = lti_platform.claims(embed, NONCE, aud=[client, "other"])
        assert refusal(lti_platform, lti_platform.sign(claims)) == "azp"
        claims["azp"] = client
        assert verify(lti_platform, lti_platform.sign(claims)).sub == "sub-ada"

    def test_a_small_clock_difference_is_accepted(self, lti_platform, embed):
        now = int(time.time())
        early = lti_platform.claims(embed, NONCE, iat=now + 30, exp=now + 300)
        late = lti_platform.claims(embed, NONCE, iat=now - 300, exp=now - 30)
        assert verify(lti_platform, lti_platform.sign(early))
        assert verify(lti_platform, lti_platform.sign(late))

    @pytest.mark.parametrize(
        "value", [None, "", 5, "junk", "a.b.c", "x" * (32 * 1024 + 1)]
    )
    def test_malformed(self, lti_platform, value):
        assert refusal(lti_platform, value) == "id_token"
        assert lti_platform.requests == []

    def test_unsigned(self, lti_platform, embed):
        claims = lti_platform.claims(embed, NONCE)
        id_token = jwt.encode(claims, None, algorithm="none", headers={"kid": "key-1"})
        assert refusal(lti_platform, id_token) == "alg"

    def test_signed_with_the_public_key_as_a_shared_secret(self, lti_platform, embed):
        """Algorithm confusion: the public key is no secret, so HS256 with it
        must not count as the platform's signature."""
        claims = lti_platform.claims(embed, NONCE)
        id_token = jwt.encode(
            claims, "public" * 10, algorithm="HS256", headers={"kid": "key-1"}
        )
        assert refusal(lti_platform, id_token) == "alg"

    def test_another_rsa_algorithm(self, lti_platform, embed):
        id_token = lti_platform.sign(
            lti_platform.claims(embed, NONCE), algorithm="RS512"
        )
        assert refusal(lti_platform, id_token) == "alg"

    def test_no_key_id(self, lti_platform, embed):
        id_token = lti_platform.sign(
            lti_platform.claims(embed, NONCE),
            kid=None,
            key=lti_platform.keys["key-1"],
        )
        assert refusal(lti_platform, id_token) == "kid"

    def test_signed_by_someone_else(self, lti_platform, embed):
        id_token = lti_platform.sign(
            lti_platform.claims(embed, NONCE), key=rsa_key("someone-else")
        )
        assert refusal(lti_platform, id_token) == "signature"

    def test_changed_after_signing(self, lti_platform, embed):
        header, _, signature = lti_platform.sign(
            lti_platform.claims(embed, NONCE)
        ).split(".")
        changed = json.dumps(lti_platform.claims(embed, NONCE, sub="someone-else"))
        payload = base64.urlsafe_b64encode(changed.encode()).rstrip(b"=").decode()
        assert refusal(lti_platform, f"{header}.{payload}.{signature}") == "signature"

    def test_a_key_in_the_token_itself_is_ignored(self, lti_platform, embed):
        own = rsa_key("someone-else")
        id_token = jwt.encode(
            lti_platform.claims(embed, NONCE),
            own,
            algorithm="RS256",
            headers={
                "kid": "key-1",
                "jwk": public_jwk("key-1", own),
                "jku": "https://evil.example/jwks",
            },
        )
        assert refusal(lti_platform, id_token) == "signature"

    def test_a_short_platform_key(self, lti_platform, embed):
        lti_platform.keys = {"short": rsa_key("short", bits=1024)}
        id_token = lti_platform.sign(lti_platform.claims(embed, NONCE), kid="short")
        assert refusal(lti_platform, id_token) == "weak_key"

    @pytest.mark.parametrize("roles", ["Learner", {"a": 1}, 5, None])
    def test_odd_roles_are_no_roles(self, lti_platform, embed, roles):
        claims = lti_platform.claims(embed, NONCE, roles=roles)
        assert verify(lti_platform, lti_platform.sign(claims)).roles == []

    @pytest.mark.parametrize("ags", ["x", [], {"lineitem": 5}, {"scope": "x"}, {}])
    def test_an_odd_grade_service_claim_is_no_line_item(self, lti_platform, embed, ags):
        claims = lti_platform.claims(embed, NONCE, ags=ags)
        launch = verify(lti_platform, lti_platform.sign(claims))
        assert (launch.lineitem_url, launch.ags_scopes) == ("", [])


class TestKeySet:
    """When Purplex asks the platform for its keys again."""

    @pytest.fixture
    def clock(self):
        """``clock.now += seconds`` moves the key set's age."""

        class Clock:
            now = time.time()

        clock = Clock()
        with patch.object(lti_oidc.time, "time", side_effect=lambda: clock.now):
            yield clock

    def _token(self, platform, embed, kid="key-1", **options):
        return platform.sign(platform.claims(embed, NONCE), kid=kid, **options)

    def _key(self, platform, kid="key-1"):
        return lti_oidc._platform_key(platform.registration, kid)

    def test_asked_once_for_many_launches(self, lti_platform, embed):
        for _ in range(3):
            verify(lti_platform, self._token(lti_platform, embed))
        assert len(lti_platform.requests) == 1

    def test_a_new_key_is_found_when_the_known_set_is_older_than_a_minute(
        self, lti_platform, clock
    ):
        self._key(lti_platform)
        lti_platform.keys = {"key-2": rsa_key("platform-2")}
        clock.now += 61
        assert self._key(lti_platform, "key-2")["kid"] == "key-2"
        assert len(lti_platform.requests) == 2

    def test_unknown_key_ids_cannot_make_purplex_flood_the_platform(self, lti_platform):
        self._key(lti_platform)
        for number in range(20):
            with pytest.raises(LaunchError, match="kid"):
                self._key(lti_platform, f"made-up-{number}")
        assert len(lti_platform.requests) == 1

    @pytest.mark.parametrize("known", [True, False])
    def test_many_launches_at_once_fetch_the_set_once(self, lti_platform, clock, known):
        """A class opens an assignment, or someone posts forged tokens, while
        the platform is slow: one request, and everyone gets the key."""
        if known:
            self._key(lti_platform)
            clock.now += 3601
        answer = lti_platform.transport

        def slow(*args, **kwargs):
            time.sleep(0.3)
            return answer(*args, **kwargs)

        asked_before = len(lti_platform.requests)
        with (
            patch.object(lti_http, "transport", slow),
            ThreadPoolExecutor(max_workers=20) as pool,
        ):
            keys = list(pool.map(lambda _: self._key(lti_platform), range(20)))
        assert {key["kid"] for key in keys} == {"key-1"}
        assert len(lti_platform.requests) == asked_before + 1

    def test_nobody_waits_long_for_a_platform_that_hangs(self, lti_platform):
        asked, answered = Event(), Event()

        def hanging(*args, **kwargs):
            asked.set()
            answered.wait(10)
            raise lti_http.PlatformUnavailable("ReadTimeout")

        with (
            patch.object(lti_http, "transport", hanging),
            patch.object(lti_oidc, "_KEYS_WAIT_SECONDS", 0.1),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            first = pool.submit(self._key, lti_platform)
            assert asked.wait(10)
            with pytest.raises(LaunchError, match="keys_unavailable"):
                self._key(lti_platform)
            assert not first.done()
            answered.set()
            with pytest.raises(LaunchError, match="keys_unavailable"):
                first.result()

    def test_a_withdrawn_key_stops_working_within_the_hour(self, lti_platform, clock):
        self._key(lti_platform)
        lti_platform.keys = {"key-2": rsa_key("platform-2")}
        clock.now += 3601
        with pytest.raises(LaunchError, match="kid"):
            self._key(lti_platform)

    @pytest.mark.parametrize(
        "answer",
        [
            lti_http.PlatformUnavailable("ConnectTimeout"),
            PlatformResponse(500, b""),
            PlatformResponse(302, b""),
            PlatformResponse(200, b"<html>"),
            PlatformResponse(200, b"[]"),
            PlatformResponse(200, b'{"keys": []}'),
            PlatformResponse(200, b'{"keys": "x"}'),
        ],
    )
    def test_the_known_keys_outlast_a_platform_that_is_down(
        self, lti_platform, clock, answer
    ):
        self._key(lti_platform)
        lti_platform.key_set_answer = answer
        clock.now += 3601
        assert self._key(lti_platform)["kid"] == "key-1"
        # Not asked again at every launch.
        assert self._key(lti_platform)["kid"] == "key-1"
        assert len(lti_platform.requests) == 2

    def test_no_keys_at_all(self, lti_platform):
        lti_platform.key_set_answer = lti_http.PlatformUnavailable("ConnectTimeout")
        for _ in range(3):
            with pytest.raises(LaunchError, match="keys_unavailable"):
                self._key(lti_platform)
        assert len(lti_platform.requests) == 1

    def test_only_rsa_signing_keys_count(self, lti_platform):
        good = public_jwk("good", rsa_key("platform-1"))
        others = [
            {**good, "kid": "enc", "use": "enc"},
            {**good, "kid": "ec", "kty": "EC"},
            {**good, "kid": "rs512", "alg": "RS512"},
            {"kty": "RSA"},
            "junk",
        ]
        lti_platform.key_set_answer = PlatformResponse(
            200, json.dumps({"keys": [*others, good]}).encode()
        )
        assert self._key(lti_platform, "good")["kid"] == "good"
        for kid in ("enc", "ec", "rs512"):
            with pytest.raises(LaunchError, match="kid"):
                self._key(lti_platform, kid)

    def test_a_changed_key_set_address_is_used_at_once(self, lti_platform):
        self._key(lti_platform)
        registration = lti_platform.registration
        registration.key_set_url = "https://sso.example.edu/other/jwks"
        self._key(lti_platform)
        assert lti_platform.requests[-1] == ("GET", registration.key_set_url)
