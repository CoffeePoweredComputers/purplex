"""Embed visitor tokens: minting, verification and what revokes them."""

import json
import subprocess
import sys
import time

import jwt
import pytest
from django.core.exceptions import ValidationError

from purplex.embed.services import session_service, token_service
from purplex.embed.services.token_service import InvalidEmbedToken
from tests.embed_helpers import visitor
from tests.factories import (
    EmbedFactory,
    LtiEmbedFactory,
    PrairieLearnEmbedFactory,
    UserProfileFactory,
)
from tests.unit.test_settings_hygiene import REPO_ROOT, _environment_for

pytestmark = [pytest.mark.unit]


class TestTokenService:
    def test_round_trip_carries_user_embed_scope_and_times(self):
        token = token_service.mint(7, "pub-id", {"problem": "p", "mode": "demo"})
        claims = token_service.decode(token)
        assert claims["sub"] == "7"
        assert claims["embed"] == "pub-id"
        assert claims["scope"] == {"problem": "p", "mode": "demo"}
        assert claims["exp"] - claims["iat"] == 2 * 60 * 60
        assert jwt.get_unverified_header(token)["alg"] == "HS256"

    def test_expired_token_is_rejected(self, settings):
        settings.EMBED_TOKEN_TTL_SECONDS = -1
        token = token_service.mint(7, "pub-id", {"problem": "p"})
        with pytest.raises(InvalidEmbedToken, match="expired"):
            token_service.decode(token)

    def test_tampered_payload_is_rejected(self):
        token = token_service.mint(7, "pub-id", {"problem": "p"})
        header, payload, signature = token.split(".")
        forged = token_service.mint(8, "pub-id", {"problem": "p"}).split(".")[1]
        with pytest.raises(InvalidEmbedToken):
            token_service.decode(f"{header}.{forged}.{signature}")
        with pytest.raises(InvalidEmbedToken):
            token_service.decode(f"{header}.{payload}.{signature[:-2]}AA")

    def test_token_signed_with_another_secret_is_rejected(self, settings):
        settings.EMBED_TOKEN_SECRET = "one-secret"  # pragma: allowlist secret
        token = token_service.mint(7, "pub-id", {"problem": "p"})
        settings.EMBED_TOKEN_SECRET = "another-secret"  # pragma: allowlist secret
        with pytest.raises(InvalidEmbedToken, match="Signature"):
            token_service.decode(token)

    def test_secret_key_itself_does_not_sign_embed_tokens(self, settings):
        """The key is derived with its own label, not SECRET_KEY verbatim."""
        now = int(time.time())
        token = jwt.encode(
            {
                "sub": "7",
                "embed": "pub-id",
                "scope": {"problem": "p"},
                "iat": now,
                "exp": now + 60,
            },
            settings.SECRET_KEY,
            algorithm="HS256",
        )
        with pytest.raises(InvalidEmbedToken):
            token_service.decode(token)

    def test_none_algorithm_is_rejected(self):
        token = jwt.encode(
            {"sub": "7", "embed": "e", "scope": {"problem": "p"}},
            key=None,
            algorithm="none",
        )
        with pytest.raises(InvalidEmbedToken):
            token_service.decode(token)

    @pytest.mark.parametrize(
        "claims",
        [
            {"sub": "x7", "embed": "e", "scope": {"problem": "p"}},
            {"sub": "7", "embed": "e", "scope": "p"},
            {"sub": "7", "embed": "e", "scope": {}},
        ],
    )
    def test_malformed_claims_are_rejected(self, claims):
        now = int(time.time())
        token = jwt.encode(
            {**claims, "iat": now, "exp": now + 60},
            token_service._signing_key(),
            algorithm="HS256",
        )
        with pytest.raises(InvalidEmbedToken):
            token_service.decode(token)

    def test_missing_expiry_is_rejected(self):
        token = jwt.encode(
            {"sub": "7", "embed": "e", "scope": {"problem": "p"}, "iat": 1},
            token_service._signing_key(),
            algorithm="HS256",
        )
        with pytest.raises(InvalidEmbedToken):
            token_service.decode(token)


@pytest.mark.django_db
class TestEmbedClean:
    """The admin's check: a demo or SPLICE embed records submissions under a
    problem set that contains its problem."""

    @pytest.mark.parametrize("mode", ["demo", "splice"])
    def test_anonymous_modes_need_a_problem_set(self, mode):
        embed = EmbedFactory(mode=mode)
        embed.full_clean()
        embed.problem_set = None
        with pytest.raises(ValidationError, match="needs a problem set"):
            embed.full_clean()

    @pytest.mark.parametrize("mode", ["demo", "splice"])
    def test_the_problem_set_must_contain_the_problem(self, mode):
        embed = EmbedFactory(mode=mode)
        embed.problem_set = EmbedFactory().problem_set
        with pytest.raises(ValidationError, match="does not contain"):
            embed.full_clean()

    def test_an_lti_embed_and_only_that_has_a_registration(self):
        embed = LtiEmbedFactory()
        embed.full_clean()
        registration, embed.lti_registration = embed.lti_registration, None
        with pytest.raises(ValidationError, match="needs a registration"):
            embed.full_clean()
        demo = EmbedFactory()
        demo.lti_registration = registration
        with pytest.raises(ValidationError, match="Only an LTI embed"):
            demo.full_clean()

    def test_an_lti_embed_needs_a_problem_set(self):
        embed = LtiEmbedFactory()
        embed.problem_set = None
        with pytest.raises(ValidationError, match="needs a problem set"):
            embed.full_clean()


@pytest.mark.django_db
class TestAuthenticate:
    @pytest.mark.parametrize("mode", ["demo", "splice"])
    def test_valid_token_gives_user_and_scope(self, mode):
        embed = EmbedFactory(mode=mode)
        user, token = visitor(embed)

        authed, scope = session_service.authenticate(token)

        assert authed == user
        assert scope.public_id == embed.public_id
        assert scope.problem_slug == embed.problem.slug
        assert scope.problem_id == embed.problem_id
        assert scope.user_id == user.id
        assert scope.mode == mode

    def test_inactive_embed_revokes_tokens(self):
        embed = EmbedFactory()
        _, token = visitor(embed)
        embed.active = False
        embed.save()
        with pytest.raises(InvalidEmbedToken, match="inactive"):
            session_service.authenticate(token)

    @pytest.mark.parametrize("factory", [PrairieLearnEmbedFactory, LtiEmbedFactory])
    def test_embed_switched_to_another_mode_revokes_tokens(self, factory):
        embed = EmbedFactory()
        _, token = visitor(embed)
        identified = factory()
        embed.mode = identified.mode
        embed.pl_integration = identified.pl_integration
        embed.lti_registration = identified.lti_registration
        embed.save()
        with pytest.raises(InvalidEmbedToken, match="changed mode"):
            session_service.authenticate(token)

    @pytest.mark.parametrize(
        ("token_mode", "factory"),
        [("pl", LtiEmbedFactory), ("lti", PrairieLearnEmbedFactory)],
    )
    def test_identified_modes_are_not_interchangeable(self, token_mode, factory):
        embed = factory()
        user = UserProfileFactory(**{token_mode: True}).user
        token = token_service.mint(
            user.id,
            embed.public_id,
            {"problem": embed.problem.slug, "mode": token_mode, "launch": 1},
        )
        with pytest.raises(InvalidEmbedToken, match="changed mode"):
            session_service.authenticate(token)

    @pytest.mark.parametrize(
        ("first", "then"), [("demo", "splice"), ("splice", "demo")]
    )
    def test_anonymous_modes_are_interchangeable(self, first, then):
        embed = EmbedFactory(mode=first)
        user, token = visitor(embed)
        embed.mode = then
        embed.save()
        authed, scope = session_service.authenticate(token)
        assert (authed, scope.mode) == (user, then)

    def test_embed_pointed_at_another_problem_revokes_tokens(self):
        embed = EmbedFactory()
        _, token = visitor(embed)
        embed.problem = EmbedFactory().problem
        embed.save()
        with pytest.raises(InvalidEmbedToken, match="another problem"):
            session_service.authenticate(token)

    def test_deleted_user_is_rejected(self):
        embed = EmbedFactory()
        user, token = visitor(embed)
        user.delete()
        with pytest.raises(InvalidEmbedToken, match="gone"):
            session_service.authenticate(token)

    def test_token_for_a_firebase_account_is_rejected(self):
        """Even a correctly signed token cannot act as a normal account."""
        embed = EmbedFactory()
        user = UserProfileFactory().user
        token = token_service.mint(
            user.id,
            embed.public_id,
            {"problem": embed.problem.slug, "mode": embed.mode},
        )
        with pytest.raises(InvalidEmbedToken, match="gone"):
            session_service.authenticate(token)


class TestDemoSettings:
    """Defaults, and DEMO_DAILY_SUBMISSION_CAP cannot exceed 2,000."""

    NAMES = (
        "DEMO_DAILY_SUBMISSION_CAP",
        "DEMO_SESSIONS_PER_IP_PER_HOUR",
        "DEMO_SUBMISSIONS_PER_VISITOR",
        "DEMO_SUBMISSIONS_PER_IP_PER_DAY",
        "DEMO_DAILY_PROBE_CAP",
        "DEMO_MAX_INPUT_BYTES",
        "EMBED_TOKEN_TTL_SECONDS",
        "DEMO_SSE_MAX_STREAM_SECONDS",
        "SSE_MAX_STREAM_SECONDS",
    )

    def _settings(self, tmp_path, cap=None):
        env = _environment_for("development", tmp_path)
        if cap is not None:
            env["DEMO_DAILY_SUBMISSION_CAP"] = cap
        script = (
            "import json, django; django.setup();"
            "from django.conf import settings;"
            f"print(json.dumps({{n: getattr(settings, n) for n in {self.NAMES!r}}}))"
        )
        return subprocess.run(
            [sys.executable, "-c", script],
            env=env,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_defaults(self, tmp_path):
        result = self._settings(tmp_path)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout.strip().splitlines()[-1]) == {
            "DEMO_DAILY_SUBMISSION_CAP": 500,
            "DEMO_SESSIONS_PER_IP_PER_HOUR": 60,
            "DEMO_SUBMISSIONS_PER_VISITOR": 30,
            "DEMO_SUBMISSIONS_PER_IP_PER_DAY": 300,
            "DEMO_DAILY_PROBE_CAP": 5000,
            "DEMO_MAX_INPUT_BYTES": 4096,
            "EMBED_TOKEN_TTL_SECONDS": 7200,
            "DEMO_SSE_MAX_STREAM_SECONDS": 600,
            "SSE_MAX_STREAM_SECONDS": 3600,
        }

    def test_hard_maximum_is_enforced(self, tmp_path):
        result = self._settings(tmp_path, "2001")
        assert result.returncode != 0
        assert "DEMO_DAILY_SUBMISSION_CAP must be between 0 and 2000" in result.stderr

    def test_maximum_itself_is_accepted(self, tmp_path):
        result = self._settings(tmp_path, "2000")
        assert result.returncode == 0, result.stderr
        values = json.loads(result.stdout.strip().splitlines()[-1])
        assert values["DEMO_DAILY_SUBMISSION_CAP"] == 2000
