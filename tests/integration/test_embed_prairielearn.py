"""PrairieLearn embeds: signed launches, identified accounts, in-embed
consent, score tokens, caps and queue, scope, framing and research export."""

import json
import time
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.utils import timezone
from redis.exceptions import ConnectionError as RedisConnectionError
from rest_framework.test import APIClient

from purplex.embed import pl_protocol
from purplex.embed.models import PrairieLearnAccount, PrairieLearnLaunch
from purplex.embed.services import token_service
from purplex.problems_app.tasks.pipeline import execute_debug_fix_pipeline
from purplex.submissions.models import Submission
from purplex.users_app.models import AccountKind, ConsentMethod, UserConsent
from purplex.users_app.repositories.consent_repository import ConsentRepository
from purplex.users_app.services.authentication_service import AuthenticationService
from tests.embed_helpers import (
    embed_client,
    pl_key,
    pl_launch,
    pl_visitor,
    visitor,
)
from tests.factories import (
    CodeVariationFactory,
    DebugFixProblemFactory,
    EiplProblemFactory,
    EmbedFactory,
    McqProblemFactory,
    PrairieLearnEmbedFactory,
    PrairieLearnIntegrationFactory,
    PrairieLearnKeyFactory,
    PrairieLearnSubmissionFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetFactory,
    RefuteProblemFactory,
    SegmentationAnalysisFactory,
    SubmissionFactory,
    TestExecutionFactory,
    UserConsentFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

SESSION_URL = "/api/embed/session/"
CONSENT_URL = "/api/embed/consent/"
PROBLEM_URL = "/api/embed/problem/"
LAST_URL = "/api/embed/last-submission/"
SCORE_URL = "/api/embed/score/"
SUBMIT_URL = "/api/submit/"
FIXED_CODE = "def add(a, b):\n    return a + b"


@pytest.fixture
def enabled(settings):
    settings.DEMO_EMBED_ENABLED = True
    settings.PRAIRIELEARN_EMBED_ENABLED = True


@pytest.fixture
def embed(enabled):
    return PrairieLearnEmbedFactory()


@pytest.fixture
def no_demo_machinery():
    """Fail the test if any demo cap, counter or queue guard is consulted."""
    boom = AssertionError("demo machinery used for an identified student")
    with (
        patch(
            "purplex.embed.services.session_service.demo_queue_is_healthy",
            side_effect=boom,
        ),
        patch(
            "purplex.embed.services.demo_limits.get_rate_limit_client",
            side_effect=boom,
        ),
    ):
        yield


@pytest.fixture
def queued():
    with patch.object(execute_debug_fix_pipeline, "apply_async") as apply_async:
        apply_async.return_value.id = "task-id"
        yield apply_async


def _start(embed, launch):
    return APIClient().post(
        SESSION_URL, {"public_id": embed.public_id, "launch": launch}, format="json"
    )


# ─── Signed launch → identified session ────────────────────────────


@pytest.mark.usefixtures("no_demo_machinery")
class TestLaunch:
    def test_verified_launch_creates_an_identified_session(self, embed):
        response = _start(embed, pl_launch(embed, uid="ada@example.edu"))

        assert response.status_code == 201, response.data
        assert response.data["identified"] is True
        assert response.data["problem_slug"] == embed.problem.slug
        claims = token_service.decode(response.data["token"])
        assert claims["scope"]["mode"] == "pl"
        launch = PrairieLearnLaunch.objects.get(pk=claims["scope"]["launch"])
        assert launch.account.uid == "ada@example.edu"
        assert (launch.variant, launch.question) == ("4242", "purplex/q1")
        assert (launch.course_instance, launch.assessment) == ("ci1", "hw1")
        assert launch.key == pl_key(embed)

        user = User.objects.get(pk=int(claims["sub"]))
        assert user.profile.account_kind == AccountKind.PL
        assert user.profile.firebase_uid.startswith("pl:")
        assert user.email.endswith("@pl.invalid")
        assert not user.has_usable_password()
        assert "sessionid" not in response.cookies
        assert Session.objects.count() == 0

    def test_one_account_per_student_per_integration(self, embed):
        first = _start(embed, pl_launch(embed, uid="ada@example.edu"))
        second = _start(embed, pl_launch(embed, uid="ada@example.edu"))
        other_student = _start(embed, pl_launch(embed, uid="bob@example.edu"))
        subs = [
            token_service.decode(r.data["token"])["sub"]
            for r in (first, second, other_student)
        ]
        assert subs[0] == subs[1] != subs[2]
        assert PrairieLearnAccount.objects.count() == 2

    def test_language_seeds_a_new_account_only(self, embed):
        def start(language):
            response = APIClient().post(
                SESSION_URL,
                {
                    "public_id": embed.public_id,
                    "launch": pl_launch(embed, uid="ada@example.edu"),
                    "language": language,
                },
                format="json",
            )
            assert response.status_code == 201, response.data
            sub = token_service.decode(response.data["token"])["sub"]
            return User.objects.get(pk=int(sub))

        assert start("es").profile.language_preference == "es"
        # A returning student keeps the preference they have.
        assert start("en").profile.language_preference == "es"
        no_language = _start(embed, pl_launch(embed, uid="bob@example.edu"))
        sub = token_service.decode(no_language.data["token"])["sub"]
        assert User.objects.get(pk=int(sub)).profile.language_preference == "en"

    def test_unsupported_language_is_refused(self, embed):
        response = APIClient().post(
            SESSION_URL,
            {
                "public_id": embed.public_id,
                "launch": pl_launch(embed),
                "language": "xx",
            },
            format="json",
        )
        assert response.status_code == 400
        assert PrairieLearnAccount.objects.count() == 0

    def test_same_uid_in_another_integration_is_another_account(self, enabled):
        a, b = PrairieLearnEmbedFactory(), PrairieLearnEmbedFactory()
        sub_a = token_service.decode(
            _start(a, pl_launch(a, uid="ada@example.edu")).data["token"]
        )["sub"]
        sub_b = token_service.decode(
            _start(b, pl_launch(b, uid="ada@example.edu")).data["token"]
        )["sub"]
        assert sub_a != sub_b

    def test_never_merged_with_a_firebase_account(self, embed):
        firebase = UserProfileFactory(user__email="ada@example.edu").user
        response = _start(embed, pl_launch(embed, uid="ada@example.edu"))
        sub = int(token_service.decode(response.data["token"])["sub"])
        assert sub != firebase.id
        firebase.profile.refresh_from_db()
        assert firebase.profile.account_kind == AccountKind.FIREBASE

    def test_replayed_launch_gets_no_session(self, embed):
        launch = pl_launch(embed)
        assert _start(embed, launch).status_code == 201
        replay = _start(embed, launch)
        assert replay.status_code == 403
        assert replay.data["code"] == "invalid_launch"
        assert PrairieLearnLaunch.objects.count() == 1

    @pytest.mark.parametrize("launch", [None, "", "garbage", 5, ["x"], {"a": 1}])
    def test_missing_or_malformed_launch_gets_no_session(self, embed, launch):
        response = _start(embed, launch)
        assert response.status_code == 403
        assert response.data["code"] == "invalid_launch"
        assert not User.objects.filter(profile__account_kind=AccountKind.PL).exists()

    @pytest.mark.parametrize(
        "field",
        [
            "embed",
            "uid",
            "variant",
            "question",
            "course_instance",
            "assessment",
            "nonce",
            "iat",
            "exp",
            "v",
        ],
    )
    def test_tampered_field_gets_no_session(self, embed, field):
        import base64
        import json

        prefix, body, mac = pl_launch(embed).split(".")
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        value = claims[field]
        claims[field] = value + 1 if isinstance(value, int) else value + "x"
        new_body = (
            base64.urlsafe_b64encode(
                json.dumps(claims, sort_keys=True, separators=(",", ":")).encode()
            )
            .rstrip(b"=")
            .decode()
        )
        response = _start(embed, f"{prefix}.{new_body}.{mac}")
        assert response.status_code == 403
        assert not PrairieLearnAccount.objects.exists()

    def test_tampered_signature_gets_no_session(self, embed):
        launch = pl_launch(embed)
        forged = launch[:-2] + ("AA" if not launch.endswith("AA") else "BB")
        assert _start(embed, forged).status_code == 403

    def test_expired_launch_gets_no_session(self, embed):
        old = int(time.time()) - pl_protocol.CLOCK_LEEWAY_SECONDS - 400
        key = pl_key(embed)
        launch = pl_protocol.sign_launch(
            key.secret, key.key_id, embed=embed.public_id, uid="a", variant="1",
            iat=old, ttl=300,
        )  # fmt: skip
        assert _start(embed, launch).status_code == 403

    def test_future_launch_gets_no_session(self, embed):
        key = pl_key(embed)
        launch = pl_protocol.sign_launch(
            key.secret, key.key_id, embed=embed.public_id, uid="a", variant="1",
            iat=int(time.time()) + 3600,
        )  # fmt: skip
        assert _start(embed, launch).status_code == 403

    def test_wrong_secret_gets_no_session(self, embed):
        key = pl_key(embed)
        launch = pl_protocol.sign_launch(
            "not-the-secret", key.key_id, embed=embed.public_id, uid="a", variant="1"
        )
        assert _start(embed, launch).status_code == 403

    def test_unknown_kid_gets_no_session(self, embed):
        key = pl_key(embed)
        launch = pl_protocol.sign_launch(
            key.secret, "nosuchkid", embed=embed.public_id, uid="a", variant="1"
        )
        assert _start(embed, launch).status_code == 403

    def test_key_of_another_integration_gets_no_session(self, embed):
        foreign = PrairieLearnKeyFactory()  # its own integration
        launch = pl_launch(embed, key=foreign)
        assert _start(embed, launch).status_code == 403

    def test_inactive_key_gets_no_session(self, embed):
        key = pl_key(embed)
        key.active = False
        key.save()
        assert _start(embed, pl_launch(embed, key=key)).status_code == 403

    def test_rotated_key_works(self, embed):
        old = pl_key(embed)
        new = PrairieLearnKeyFactory(integration=embed.pl_integration)
        assert _start(embed, pl_launch(embed, key=new)).status_code == 201
        assert _start(embed, pl_launch(embed, key=old)).status_code == 201

    def test_launch_for_another_embed_gets_no_session(self, embed):
        sibling = PrairieLearnEmbedFactory(
            pl_integration=embed.pl_integration, key=False
        )
        launch = pl_launch(sibling, key=pl_key(embed))
        response = _start(embed, launch)
        assert response.status_code == 403
        # ...and it still works where it belongs.
        assert _start(sibling, launch).status_code == 201

    def test_flag_off_is_404(self, embed, settings):
        settings.PRAIRIELEARN_EMBED_ENABLED = False
        assert _start(embed, pl_launch(embed)).status_code == 404

    def test_demo_flag_off_is_404(self, embed, settings):
        settings.DEMO_EMBED_ENABLED = False
        assert _start(embed, pl_launch(embed)).status_code == 404

    def test_inactive_integration_is_404(self, embed):
        embed.pl_integration.active = False
        embed.pl_integration.save()
        assert _start(embed, pl_launch(embed)).status_code == 404

    def test_deactivated_account_gets_no_session(self, embed):
        response = _start(embed, pl_launch(embed, uid="ada@example.edu"))
        user = User.objects.get(
            pk=int(token_service.decode(response.data["token"])["sub"])
        )
        user.is_active = False
        user.save()
        assert _start(embed, pl_launch(embed, uid="ada@example.edu")).status_code == 403

    def test_demo_embed_ignores_a_launch(self, enabled):
        """A launch never upgrades an anonymous embed to an identified one."""
        demo = EmbedFactory()
        with (
            patch(
                "purplex.embed.services.session_service.demo_queue_is_healthy",
                return_value=True,
            ),
            patch("purplex.embed.services.demo_limits.count_session"),
        ):
            response = APIClient().post(
                SESSION_URL,
                {"public_id": demo.public_id, "launch": "pxl1.x.y"},
                format="json",
            )
        assert response.status_code == 201
        assert "identified" not in response.data
        user = User.objects.get(
            pk=int(token_service.decode(response.data["token"])["sub"])
        )
        assert user.profile.account_kind == AccountKind.DEMO


# ─── The identified token ──────────────────────────────────────────


class TestIdentifiedToken:
    def test_reaches_its_problem(self, embed):
        _, token = pl_visitor(embed)
        response = embed_client(token).get(PROBLEM_URL)
        assert response.status_code == 200
        assert response.data["slug"] == embed.problem.slug

    def test_flag_off_refuses_it(self, embed, settings):
        _, token = pl_visitor(embed)
        settings.PRAIRIELEARN_EMBED_ENABLED = False
        assert embed_client(token).get(PROBLEM_URL).status_code == 401

    def test_deactivated_key_ends_the_session(self, embed):
        _, token = pl_visitor(embed)
        key = pl_key(embed)
        key.active = False
        key.save()
        assert embed_client(token).get(PROBLEM_URL).status_code == 401

    def test_inactive_integration_ends_the_session(self, embed):
        _, token = pl_visitor(embed)
        embed.pl_integration.active = False
        embed.pl_integration.save()
        assert embed_client(token).get(PROBLEM_URL).status_code == 401

    def test_switching_the_embed_to_demo_ends_the_session(self, embed):
        _, token = pl_visitor(embed)
        embed.mode = "demo"
        embed.pl_integration = None
        embed.save()
        assert embed_client(token).get(PROBLEM_URL).status_code == 401

    def test_demo_token_on_a_switched_embed_is_refused(self, enabled):
        demo = EmbedFactory()
        _, token = visitor(demo)
        demo.mode = "pl"
        demo.pl_integration = PrairieLearnIntegrationFactory()
        demo.save()
        assert embed_client(token).get(PROBLEM_URL).status_code == 401

    def test_mode_change_is_refused_for_that_reason(self, enabled):
        """The anonymous/identified check itself, not only the account-kind
        checks after it: a demo token on an embed now in PrairieLearn mode,
        and a PrairieLearn token on an embed now in demo mode."""
        from purplex.embed.services import session_service
        from purplex.embed.services.token_service import InvalidEmbedToken

        demo = EmbedFactory()
        _, demo_token = visitor(demo)
        demo.mode = "pl"
        demo.pl_integration = PrairieLearnIntegrationFactory()
        demo.save()
        with pytest.raises(InvalidEmbedToken, match="Embed changed mode"):
            session_service.authenticate(demo_token)

        pl = PrairieLearnEmbedFactory()
        _, pl_token = pl_visitor(pl)
        pl.mode = "demo"
        pl.pl_integration = None
        pl.save()
        with pytest.raises(InvalidEmbedToken, match="Embed changed mode"):
            session_service.authenticate(pl_token)

    def test_launch_of_another_user_is_refused(self, embed):
        """A token naming someone else's launch (only forgeable with the
        token key) is still refused."""
        user, token = pl_visitor(embed, uid="ada@example.edu")
        other, other_token = pl_visitor(embed, uid="bob@example.edu")
        other_launch = token_service.decode(other_token)["scope"]["launch"]
        forged = token_service.mint(
            user.id,
            embed.public_id,
            {"problem": embed.problem.slug, "mode": "pl", "launch": other_launch},
        )
        assert embed_client(forged).get(PROBLEM_URL).status_code == 401

    def test_demo_account_with_a_pl_scope_is_refused(self, embed):
        demo_user = UserProfileFactory(demo=True).user
        _, token = pl_visitor(embed)
        launch = token_service.decode(token)["scope"]["launch"]
        forged = token_service.mint(
            demo_user.id,
            embed.public_id,
            {"problem": embed.problem.slug, "mode": "pl", "launch": launch},
        )
        assert embed_client(forged).get(PROBLEM_URL).status_code == 401


# ─── Scope: the same deny-by-default gate ──────────────────────────


SCOPED_ENDPOINTS = [
    ("get", "/api/problems/{slug}/hints/"),
    ("post", "/api/problems/{slug}/probe/"),
    ("get", "/api/problems/{slug}/probe/status/"),
    ("get", "/api/problems/{slug}/probe/history/"),
    ("post", "/api/problems/{slug}/test-counterexample/"),
]


class TestScope:
    @pytest.mark.parametrize(("method", "template"), SCOPED_ENDPOINTS)
    def test_another_problem_is_403(self, enabled, method, template):
        embed = PrairieLearnEmbedFactory(problem=ProbeableCodeProblemFactory())
        other = ProbeableCodeProblemFactory()
        _, token = pl_visitor(embed)
        response = getattr(embed_client(token), method)(
            template.format(slug=other.slug), {}, format="json"
        )
        assert response.status_code == 403
        assert response.json()["code"] == "embed_scope"

    @pytest.mark.parametrize(
        "path",
        [
            "/api/problems/{slug}/",
            "/api/last-submission/{slug}/",
            "/api/users/me/consents/",
            "/api/problems/",
            "/api/progress/",
        ],
    )
    def test_not_allowlisted_is_403(self, embed, path):
        _, token = pl_visitor(embed)
        response = embed_client(token).get(path.format(slug=embed.problem.slug))
        assert response.status_code == 403
        assert response.json()["code"] == "embed_scope"

    def test_submit_to_another_problem_is_400(self, embed):
        _, token = pl_visitor(embed)
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": DebugFixProblemFactory().slug, "raw_input": FIXED_CODE},
            format="json",
        )
        assert response.status_code == 400
        assert Submission.objects.count() == 0

    def test_sse_token_only_opens_task_streams(self, embed):
        user, _ = pl_visitor(embed)
        sse_token = AuthenticationService.create_sse_session(user)
        response = APIClient().get("/api/progress/", HTTP_X_SSE_TOKEN=sse_token)
        assert response.status_code == 403

    def test_body_over_the_gate_limit_is_413(self, embed):
        _, token = pl_visitor(embed)
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": "#" * 17000},
            format="json",
        )
        assert response.status_code == 413


# ─── Caps and queue ────────────────────────────────────────────────


@pytest.mark.usefixtures("no_demo_machinery")
class TestCapsAndQueue:
    def test_submission_runs_on_the_default_queue_without_demo_caps(
        self, embed, queued
    ):
        user, token = pl_visitor(embed)
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": FIXED_CODE},
            format="json",
        )
        assert response.status_code == 202, response.data
        assert "queue" not in queued.call_args.kwargs
        submission = Submission.objects.get()
        assert submission.user == user
        assert submission.problem_set == embed.problem_set
        assert submission.course is None
        assert Session.objects.count() == 0

    def test_answer_over_the_demo_input_cap_is_accepted(self, embed, queued):
        _, token = pl_visitor(embed)
        long_code = FIXED_CODE + "\n" + "# padding\n" * 600  # > 4 KB, < 16 KB
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": long_code},
            format="json",
        )
        assert response.status_code == 202, response.data

    def test_probe_is_not_counted_and_uses_the_student_pool(self, enabled):
        embed = PrairieLearnEmbedFactory(problem=ProbeableCodeProblemFactory())
        _, token = pl_visitor(embed)
        with patch(
            "purplex.problems_app.views.probe_views.ProbeService.execute_probe",
            return_value={"success": True, "result": 1, "probe_status": {}},
        ) as execute:
            response = embed_client(token).post(
                f"/api/problems/{embed.problem.slug}/probe/",
                {"input": {"x": 1}},
                format="json",
            )
        assert response.status_code == 200, response.content
        assert execute.call_args.kwargs["demo"] is False

    def test_sse_stream_lifetime_is_the_normal_one(self, embed, settings):
        from purplex.problems_app.views.sse import max_stream_seconds

        user, _ = pl_visitor(embed)
        assert max_stream_seconds(user) == settings.SSE_MAX_STREAM_SECONDS
        demo_user = UserProfileFactory(demo=True).user
        assert max_stream_seconds(demo_user) == settings.DEMO_SSE_MAX_STREAM_SECONDS


# ─── Consent inside the embed ──────────────────────────────────────


class TestConsent:
    def test_status_before_any_answer(self, enabled):
        embed = PrairieLearnEmbedFactory(problem=EiplProblemFactory())
        _, token = pl_visitor(embed)
        response = embed_client(token).get(CONSENT_URL)
        assert response.status_code == 200
        assert response.data == {
            "ai_processing": {"required": True, "granted": False},
            "research_use": {"granted": False, "decided": False},
        }

    def test_ai_not_required_for_a_code_problem(self, embed):
        _, token = pl_visitor(embed)
        data = embed_client(token).get(CONSENT_URL).data
        assert data["ai_processing"]["required"] is False

    def test_grant_both_is_recorded_append_only(self, embed):
        user, token = pl_visitor(embed)
        response = embed_client(token).post(
            CONSENT_URL, {"ai_processing": True, "research_use": True}, format="json"
        )
        assert response.status_code == 201
        assert response.data["research_use"] == {"granted": True, "decided": True}
        records = UserConsent.objects.filter(user=user)
        assert {r.consent_type for r in records} == {"ai_processing", "research_use"}
        assert all(
            r.granted and r.consent_method == ConsentMethod.IN_APP for r in records
        )

    def test_research_refusal_is_recorded_and_blocks_nothing(self, embed, queued):
        user, token = pl_visitor(embed)
        response = embed_client(token).post(
            CONSENT_URL, {"ai_processing": True, "research_use": False}, format="json"
        )
        assert response.status_code == 201
        assert response.data["research_use"] == {"granted": False, "decided": True}
        refusal = UserConsent.objects.get(user=user, consent_type="research_use")
        assert refusal.granted is False
        # Work goes on.
        submit = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": FIXED_CODE},
            format="json",
        )
        assert submit.status_code == 202

    def test_withdrawal_after_grant_appends(self, embed):
        user, token = pl_visitor(embed)
        client = embed_client(token)
        client.post(CONSENT_URL, {"research_use": True}, format="json")
        client.post(CONSENT_URL, {"research_use": False}, format="json")
        records = list(
            UserConsent.objects.filter(user=user, consent_type="research_use")
            .order_by("granted_at", "id")
            .values_list("granted", flat=True)
        )
        assert records == [True, False]

    def test_returning_student_is_not_asked_again(self, embed):
        _, token = pl_visitor(embed, uid="ada@example.edu")
        embed_client(token).post(
            CONSENT_URL, {"ai_processing": True, "research_use": False}, format="json"
        )
        _, again = pl_visitor(embed, uid="ada@example.edu")
        data = embed_client(again).get(CONSENT_URL).data
        assert data["research_use"]["decided"] is True
        assert data["ai_processing"]["granted"] is True

    @pytest.mark.parametrize(
        "body",
        [{}, {"research_use": "yes"}, {"ai_processing": 1}, ["x"], {"other": True}],
    )
    def test_invalid_body_is_400(self, embed, body):
        user, token = pl_visitor(embed)
        response = embed_client(token).post(CONSENT_URL, body, format="json")
        assert response.status_code == 400
        assert not UserConsent.objects.filter(user=user).exists()

    def test_ai_types_need_ai_consent_before_submitting(self, enabled):
        embed = PrairieLearnEmbedFactory(problem=EiplProblemFactory())
        _, token = pl_visitor(embed)
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": "It adds numbers"},
            format="json",
        )
        assert response.status_code == 403
        assert Submission.objects.count() == 0

    def test_demo_visitors_cannot_read_status(self, enabled):
        _, token = visitor(EmbedFactory())
        assert embed_client(token).get(CONSENT_URL).status_code == 403

    def test_demo_visitors_still_record_only_ai_processing(self, enabled):
        user, token = visitor(EmbedFactory())
        embed_client(token).post(
            CONSENT_URL, {"ai_processing": True, "research_use": True}, format="json"
        )
        assert list(
            UserConsent.objects.filter(user=user).values_list("consent_type", flat=True)
        ) == ["ai_processing"]


# ─── Research export ───────────────────────────────────────────────


class TestResearchExport:
    def test_included_only_with_research_consent(self, embed):
        granted, token = pl_visitor(embed, uid="ada@example.edu")
        embed_client(token).post(CONSENT_URL, {"research_use": True}, format="json")
        refused, token = pl_visitor(embed, uid="bob@example.edu")
        embed_client(token).post(CONSENT_URL, {"research_use": False}, format="json")
        silent, _ = pl_visitor(embed, uid="cy@example.edu")
        withdrew, token = pl_visitor(embed, uid="di@example.edu")
        embed_client(token).post(CONSENT_URL, {"research_use": True}, format="json")
        embed_client(token).post(CONSENT_URL, {"research_use": False}, format="json")

        exportable = set(ConsentRepository.research_exportable_user_ids().values_list(
            "user_id", flat=True
        ))  # fmt: skip
        assert granted.id in exportable
        assert {refused.id, silent.id, withdrew.id}.isdisjoint(exportable)

    def test_demo_visitors_stay_excluded(self, embed):
        demo_user = UserProfileFactory(demo=True).user
        UserConsentFactory(user=demo_user, consent_type="research_use", granted=True)
        exportable = ConsentRepository.research_exportable_user_ids().values_list(
            "user_id", flat=True
        )
        assert demo_user.id not in set(exportable)

    def test_submissions_appear_in_the_research_export(self, embed):
        from purplex.submissions.repositories.submission_repository import (
            SubmissionRepository,
        )

        granted, token = pl_visitor(embed, uid="ada@example.edu")
        embed_client(token).post(CONSENT_URL, {"research_use": True}, format="json")
        refused, token = pl_visitor(embed, uid="bob@example.edu")
        embed_client(token).post(CONSENT_URL, {"research_use": False}, format="json")
        for user in (granted, refused):
            SubmissionFactory(
                user=user, problem=embed.problem, problem_set=embed.problem_set
            )
        exported = SubmissionRepository.get_for_research_export()
        users = {s.user_id for s in exported}
        assert granted.id in users
        assert refused.id not in users


# ─── Score tokens ──────────────────────────────────────────────────


def _graded(user, embed, token=None, **fields):
    """A graded submission of ``user`` on ``embed``'s problem.

    With ``token`` (the visitor's embed token), it is recorded as made in
    that token's launch, as the submit view records it.
    """
    submission = SubmissionFactory(
        user=user,
        problem=embed.problem,
        problem_set=embed.problem_set,
        submission_type=fields.pop("submission_type", "debug_fix"),
        execution_status=fields.pop("execution_status", "completed"),
        score=fields.pop("score", 80),
        **fields,
    )
    if token is not None:
        PrairieLearnSubmissionFactory(
            launch_id=token_service.decode(token)["scope"]["launch"],
            submission=submission,
        )
    return submission


class TestScoreToken:
    def test_issues_a_token_the_element_verifies(self, embed):
        user, token = pl_visitor(embed, uid="ada@example.edu", variant="77")
        submission = _graded(user, embed, token, score=80)
        response = embed_client(token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 200, response.data
        assert response.data["score"] == 0.8

        key = pl_key(embed)
        claims = pl_protocol.verify_score(
            response.data["score_token"],
            {key.key_id: key.secret},
            embed=embed.public_id,
            uid="ada@example.edu",
            variant="77",
            question="purplex/q1",
            course_instance="ci1",
            assessment="hw1",
        )
        assert claims["score"] == 80
        assert claims["submission"] == str(submission.submission_id)
        launch = PrairieLearnLaunch.objects.get(
            pk=token_service.decode(token)["scope"]["launch"]
        )
        assert claims["nonce"] == launch.nonce

    def test_token_is_refused_for_another_student_or_variant(self, embed):
        user, token = pl_visitor(embed, uid="ada@example.edu", variant="77")
        submission = _graded(user, embed, token)
        score_token = (
            embed_client(token)
            .post(
                SCORE_URL,
                {"submission_id": str(submission.submission_id)},
                format="json",
            )
            .data["score_token"]
        )
        key = pl_key(embed)
        expect = {
            "embed": embed.public_id,
            "uid": "ada@example.edu",
            "variant": "77",
            "question": "purplex/q1",
            "course_instance": "ci1",
            "assessment": "hw1",
        }
        for field, other in [
            ("uid", "bob@example.edu"),
            ("variant", "78"),
            ("course_instance", "ci2"),
            ("assessment", "exam1"),
        ]:
            with pytest.raises(pl_protocol.TokenError) as error:
                pl_protocol.verify_score(
                    score_token, {key.key_id: key.secret}, **{**expect, field: other}
                )
            assert error.value.reason == "mismatch"

    def test_someone_elses_submission_is_404(self, embed):
        _, token = pl_visitor(embed, uid="ada@example.edu")
        bob, _ = pl_visitor(embed, uid="bob@example.edu")
        submission = _graded(bob, embed)
        response = embed_client(token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 404

    def test_ungraded_submission_is_404(self, embed):
        user, token = pl_visitor(embed)
        submission = _graded(user, embed, token, execution_status="processing")
        response = embed_client(token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 404

    def test_submission_from_before_this_launch_is_404(self, embed):
        user, token = pl_visitor(embed)
        submission = _graded(user, embed, token)
        Submission.objects.filter(pk=submission.pk).update(
            submitted_at=timezone.now() - timedelta(hours=1)
        )
        response = embed_client(token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 404

    def test_work_done_in_another_embed_earns_no_token(self, embed):
        """Two embeds of one integration show the same problem (say homework
        and an exam): work done in one earns no token for the other, even
        when it was submitted after the other's launch."""
        exam = PrairieLearnEmbedFactory(
            problem=embed.problem,
            problem_set=ProblemSetFactory(),
            pl_integration=embed.pl_integration,
            key=False,
        )
        uid = "ada@example.edu"
        _, exam_token = pl_visitor(exam, uid=uid, variant="9001", question="exam/q1")
        user, hw_token = pl_visitor(embed, uid=uid, variant="17", question="hw/q1")
        submission = _graded(user, embed, hw_token, score=100)

        response = embed_client(exam_token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 404
        # The launch the work was done in still gets its token.
        response = embed_client(hw_token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 200

    def test_work_done_in_another_launch_of_the_embed_earns_no_token(self, embed):
        """Two variants of one question open at once: each launch gets tokens
        only for the work done in it."""
        uid = "ada@example.edu"
        _, first_token = pl_visitor(embed, uid=uid, variant="1")
        user, second_token = pl_visitor(embed, uid=uid, variant="2")
        submission = _graded(user, embed, second_token, score=100)

        response = embed_client(first_token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 404

    def test_work_not_submitted_through_the_embed_earns_no_token(self, embed):
        user, token = pl_visitor(embed)
        submission = _graded(user, embed, score=100)
        response = embed_client(token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 404

    @pytest.mark.usefixtures("no_demo_machinery")
    def test_a_submission_through_the_embed_earns_a_token(self, embed, queued):
        """The submit view records the launch: the full path, not a factory."""
        user, token = pl_visitor(embed, uid="ada@example.edu", variant="77")
        client = embed_client(token)
        response = client.post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": FIXED_CODE},
            format="json",
        )
        assert response.status_code == 202, response.data
        submission = Submission.objects.get(user=user)
        Submission.objects.filter(pk=submission.pk).update(
            execution_status="completed", score=100
        )
        response = client.post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 200, response.data
        assert response.data["score"] == 1

    def test_submission_on_another_problem_is_404(self, embed):
        user, token = pl_visitor(embed)
        submission = SubmissionFactory(
            user=user, execution_status="completed", score=100
        )
        response = embed_client(token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 404

    @pytest.mark.parametrize("submission_id", [None, "", "not-a-uuid", 5])
    def test_bad_submission_id_is_404(self, embed, submission_id):
        _, token = pl_visitor(embed)
        response = embed_client(token).post(
            SCORE_URL, {"submission_id": submission_id}, format="json"
        )
        assert response.status_code == 404

    def test_demo_visitors_get_no_score_token(self, enabled):
        demo = EmbedFactory()
        user, token = visitor(demo)
        submission = _graded(user, demo)
        response = embed_client(token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 403

    def test_normal_users_are_refused(self, enabled):
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        assert client.post(SCORE_URL, {}, format="json").status_code == 403

    def test_deactivated_key_issues_nothing(self, embed):
        user, token = pl_visitor(embed)
        submission = _graded(user, embed, token)
        key = pl_key(embed)
        key.active = False
        key.save()
        response = embed_client(token).post(
            SCORE_URL, {"submission_id": str(submission.submission_id)}, format="json"
        )
        assert response.status_code == 401


# ─── The last submission, shown again after a reload ───────────────


def _last(token):
    response = embed_client(token).get(LAST_URL)
    assert response.status_code == 200, response.data
    return response.data["submission"]


def _leaves(value):
    """The scalars in a JSON value, at any depth."""
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, list):
        return [value]
    return [leaf for item in value for leaf in _leaves(item)]


class TestLastSubmission:
    """PrairieLearn reloads its page to record a score: a new launch, which
    shows what the student submitted in the one before."""

    def test_null_before_any_submission(self, embed):
        _, token = pl_visitor(embed)
        assert _last(token) is None

    def test_answer_and_result_survive_the_reload(self, embed):
        user, before = pl_visitor(embed)
        submission = _graded(
            user,
            embed,
            before,
            raw_input=FIXED_CODE,
            processed_code=FIXED_CODE,
            score=50,
        )
        variation = CodeVariationFactory(
            submission=submission, generated_code=FIXED_CODE
        )
        for order, passed in enumerate((True, False)):
            TestExecutionFactory(
                submission=submission,
                code_variation=variation,
                execution_order=order,
                passed=passed,
            )
        _, after = pl_visitor(embed)

        shown = _last(after)
        assert shown["submission_id"] == str(submission.submission_id)
        assert shown["problem_type"] == "debug_fix"
        assert shown["user_input"] == FIXED_CODE
        assert shown["score"] == 50
        assert [v["code"] for v in shown["result"]["variations"]] == [FIXED_CODE]
        rows = shown["result"]["test_results"][0]["test_results"]
        assert [row["isSuccessful"] for row in rows] == [True, False]
        assert "score_token" not in json.dumps(shown)

    def test_newest_graded_submission_wins(self, embed):
        user, token = pl_visitor(embed)
        _graded(user, embed, token, raw_input="first")
        _graded(user, embed, token, raw_input="second")
        _graded(user, embed, token, raw_input="third", execution_status="processing")
        assert _last(token)["user_input"] == "second"

    def test_ungraded_submission_is_not_shown(self, embed):
        user, token = pl_visitor(embed)
        _graded(user, embed, token, execution_status="failed")
        assert _last(token) is None

    def test_another_students_submission_is_not_shown(self, embed):
        bob, bob_token = pl_visitor(embed, uid="bob@example.edu")
        _graded(bob, embed, bob_token)
        _, ada_token = pl_visitor(embed, uid="ada@example.edu")
        assert _last(ada_token) is None

    @pytest.mark.parametrize(
        "field", ["variant", "question", "course_instance", "assessment"]
    )
    def test_work_for_another_question_or_variant_is_not_shown(self, embed, field):
        user, token = pl_visitor(embed)
        _graded(user, embed, token)
        _, elsewhere = pl_visitor(embed, **{field: "other"})
        assert _last(elsewhere) is None

    def test_work_in_another_embed_is_not_shown(self, embed):
        exam = PrairieLearnEmbedFactory(
            problem=embed.problem,
            problem_set=ProblemSetFactory(),
            pl_integration=embed.pl_integration,
            key=False,
        )
        user, token = pl_visitor(embed)
        _graded(user, embed, token)
        _, exam_token = pl_visitor(exam)
        assert _last(exam_token) is None

    def test_work_not_submitted_through_the_embed_is_not_shown(self, embed):
        user, token = pl_visitor(embed)
        _graded(user, embed)
        assert _last(token) is None

    def test_locked_probeable_tests_stay_locked(self, enabled):
        embed = PrairieLearnEmbedFactory(problem=ProbeableCodeProblemFactory())
        user, token = pl_visitor(embed)
        submission = _graded(user, embed, token, submission_type="probeable_code")
        variation = CodeVariationFactory(
            submission=submission, tests_passed=1, tests_total=3
        )
        for order, passed in enumerate((True, False, False)):
            TestExecutionFactory(
                submission=submission,
                code_variation=variation,
                execution_order=order,
                passed=passed,
                expected_output=f"expected-{order}",
            )

        shown = json.dumps(_last(token))
        assert "expected-1" in shown
        assert "expected-2" not in shown

    @pytest.mark.parametrize("passed", [True, False])
    def test_reference_solution_only_as_shown_when_graded(self, enabled, passed):
        problem = ProbeableSpecProblemFactory(
            reference_solution="def mystery(x):\n    return x * 2  # hidden"
        )
        embed = PrairieLearnEmbedFactory(problem=problem)
        user, token = pl_visitor(embed)
        submission = _graded(
            user,
            embed,
            token,
            submission_type="probeable_spec",
            passed_all_tests=passed,
            is_correct=passed,
            score=100 if passed else 0,
        )
        CodeVariationFactory(
            submission=submission, tests_passed=int(passed), tests_total=1
        )
        SegmentationAnalysisFactory(submission=submission)
        assert ("# hidden" in json.dumps(_last(token))) is passed

    def test_mcq(self, enabled):
        embed = PrairieLearnEmbedFactory(problem=McqProblemFactory())
        user, token = pl_visitor(embed)
        _graded(user, embed, token, submission_type="mcq", raw_input="a", score=0)
        shown = _last(token)
        assert shown["user_input"] == "a"
        assert shown["result"]["selected_option"]["id"] == "a"
        assert shown["result"]["correct_option"]["id"] == "b"

    def test_mcq_answer_a_set_withholds_stays_withheld(self, enabled):
        embed = PrairieLearnEmbedFactory(
            problem=McqProblemFactory(),
            problem_set=ProblemSetFactory(reveal_mcq_answers=False),
        )
        user, token = pl_visitor(embed)
        _graded(user, embed, token, submission_type="mcq", raw_input="a", score=0)
        shown = _last(token)
        assert shown["user_input"] == "a"
        assert "Option B" not in json.dumps(shown)

    # Each filter of get_latest_completed_submission on its own: rows only one
    # of them can keep out.

    def test_a_launch_of_another_account_is_not_searched(self, embed):
        """Same user on the submission, another account on its launch."""
        ada, ada_token = pl_visitor(embed, uid="ada@example.edu")
        _, bob_token = pl_visitor(embed, uid="bob@example.edu")
        _graded(ada, embed, bob_token)
        assert _last(ada_token) is None

    def test_a_submission_of_another_user_is_not_shown(self, embed):
        """Own launch, another user on the submission."""
        bob, _ = pl_visitor(embed, uid="bob@example.edu")
        _, ada_token = pl_visitor(embed, uid="ada@example.edu")
        _graded(bob, embed, ada_token)
        assert _last(ada_token) is None

    def test_work_on_the_embeds_former_problem_is_not_shown(self, embed):
        user, before = pl_visitor(embed)
        _graded(user, embed, before)
        embed.problem = DebugFixProblemFactory()
        embed.save()
        _, after = pl_visitor(embed)
        assert _last(after) is None

    def test_same_uid_in_another_integration_is_another_student(self, embed):
        user, token = pl_visitor(embed, uid="ada@example.edu")
        _graded(user, embed, token)
        elsewhere = PrairieLearnEmbedFactory(
            problem=embed.problem, problem_set=ProblemSetFactory()
        )
        assert elsewhere.pl_integration_id != embed.pl_integration_id
        _, other_token = pl_visitor(elsewhere, uid="ada@example.edu")
        assert _last(other_token) is None

    def test_expired_token_is_401(self, embed, settings):
        settings.EMBED_TOKEN_TTL_SECONDS = -1
        token = _start(embed, pl_launch(embed)).data["token"]
        assert embed_client(token).get(LAST_URL).status_code == 401

    def test_demo_visitors_are_refused(self, enabled):
        _, token = visitor(EmbedFactory())
        assert embed_client(token).get(LAST_URL).status_code == 403

    def test_normal_users_are_refused(self, enabled):
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        assert client.get(LAST_URL).status_code == 403

    def test_flag_off_refuses_it(self, embed, settings):
        _, token = pl_visitor(embed)
        settings.PRAIRIELEARN_EMBED_ENABLED = False
        assert embed_client(token).get(LAST_URL).status_code in (401, 403)


class _FakeRedis(dict):
    """The two commands the Refute outcome cache uses."""

    def set(self, key, value, ex):
        self[key] = value


class TestLastRefuteSubmission:
    """The value the function returned is not stored: it comes from a cache,
    and only without it from running the function again."""

    RUN = "purplex.problems_app.handlers.refute.handler._safe_execute"
    CACHE = "purplex.problems_app.handlers.refute.outcome_cache.get_rate_limit_client"

    @pytest.fixture(autouse=True)
    def redis(self):
        with patch(self.CACHE, return_value=_FakeRedis()) as client:
            yield client

    @pytest.fixture
    def run(self):
        with patch(
            self.RUN, return_value={"success": True, "result": -6, "error": None}
        ) as run:
            yield run

    @pytest.fixture
    def student(self, enabled):
        embed = PrairieLearnEmbedFactory(problem=RefuteProblemFactory())
        user, token = pl_visitor(embed)
        return user, embed, token

    def _stored(self, student, is_correct=True):
        user, embed, token = student
        _graded(
            user,
            embed,
            token,
            submission_type="refute",
            raw_input='{"x": -3}',
            is_correct=is_correct,
            score=100 if is_correct else 0,
        )
        return token

    def test_a_reload_after_submitting_never_runs_the_function(self, student, run):
        _, embed, token = student
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": '{"x": -3}'},
            format="json",
        )
        assert response.data["claim_disproven"] is True, response.data
        assert run.call_count == 1

        shown = _last(token)
        assert run.call_count == 1
        for field in ("claim_disproven", "input_args", "result_value", "claim_text"):
            assert shown[field] == response.data[field]

    def test_without_the_cache_the_function_runs_once(self, student, run):
        token = self._stored(student)
        first, second = _last(token), _last(token)
        assert run.call_count == 1
        assert first == second
        assert first["claim_disproven"] is True
        assert (first["input_args"], first["result_value"]) == ({"x": -3}, -6)
        # The author's stored counterexample is never shown.
        assert "expected_counterexample" not in first
        assert -5 not in _leaves(first)
        # In text too; the submission's random id may contain anything.
        texts = [v for k, v in first.items() if k != "submission_id"]
        assert not [t for t in _leaves(texts) if isinstance(t, str) and "-5" in t]

    def test_redis_down_runs_the_function(self, student, run, redis):
        redis.side_effect = RedisConnectionError("down")
        assert _last(self._stored(student))["claim_disproven"] is True

    def test_over_the_rate_limit_only_the_answer_comes_back(self, student, run):
        token = self._stored(student)
        with patch(
            "django_ratelimit.decorators.is_ratelimited", return_value=True
        ) as limited:
            shown = _last(token)
        assert limited.call_args.kwargs["rate"] == "60/m"
        assert limited.call_args.kwargs["key"] == "user"
        assert shown["user_input"] == '{"x": -3}'
        assert "claim_disproven" not in shown
        run.assert_not_called()

    @pytest.mark.parametrize("error_type", ["Busy", "Timeout", "MemoryError"])
    def test_a_failed_run_gives_the_answer_only(self, student, run, error_type):
        run.return_value = {
            "success": False,
            "result": None,
            "error": "failed",
            "error_type": error_type,
        }
        shown = _last(self._stored(student))
        assert shown["user_input"] == '{"x": -3}'
        assert "claim_disproven" not in shown
        assert "execution_error" not in shown

    @pytest.mark.parametrize(
        "outcome",
        [
            {
                "success": False,
                "result": None,
                "error": "slow",
                "error_type": "Timeout",
            },
            # Disagrees with the stored verdict: the claim holds
            {"success": True, "result": 6, "error": None},
        ],
        ids=["timeout", "disagrees"],
    )
    def test_a_run_that_shows_nothing_is_not_repeated(self, student, run, outcome):
        run.return_value = outcome
        token = self._stored(student)
        assert "claim_disproven" not in _last(token)
        assert "claim_disproven" not in _last(token)
        assert run.call_count == 1

    def test_a_run_that_disagrees_with_the_verdict_gives_the_answer_only(
        self, student, run
    ):
        shown = _last(self._stored(student, is_correct=False))
        assert shown["user_input"] == '{"x": -3}'
        assert "claim_disproven" not in shown


# ─── Account deletion ──────────────────────────────────────────────


class TestAccountDeletion:
    def test_hard_deletion_never_calls_firebase(self, embed):
        from purplex.users_app.services.data_deletion_service import (
            DataDeletionService,
        )

        user, _ = pl_visitor(embed)
        DataDeletionService.request_deletion(user)
        with patch("purplex.users_app.utils.firebase.get_firebase_service") as fb:
            result = DataDeletionService.execute_hard_deletion(user)
        assert result["status"] == "deleted"
        assert result["stats"]["firebase_deleted"] is False
        fb.assert_not_called()
        assert not PrairieLearnAccount.objects.filter(user_id=user.id).exists()

    def test_firebase_accounts_still_call_firebase(self, enabled):
        from purplex.users_app.services.data_deletion_service import (
            DataDeletionService,
        )

        user = UserProfileFactory().user
        with patch("purplex.users_app.utils.firebase.get_firebase_service") as fb:
            assert DataDeletionService._delete_firebase_account(user) is True
        fb.return_value.delete_user.assert_called_once_with(user.profile.firebase_uid)


# ─── Admin: integration and key (secret shown once) ────────────────


class TestAdmin:
    @pytest.fixture
    def admin_client(self):
        from django.test import Client

        admin = UserProfileFactory(user__is_staff=True, user__is_superuser=True).user
        client = Client()
        client.force_login(admin)
        return client

    def test_new_key_secret_is_shown_once(self, admin_client):
        from purplex.embed.models import PrairieLearnKey

        integration = PrairieLearnIntegrationFactory()
        response = admin_client.post(
            "/django-admin/embed/prairielearnkey/add/",
            {"integration": integration.id, "label": "spring"},
        )
        assert response.status_code == 200
        key = PrairieLearnKey.objects.get(integration=integration)
        body = response.content.decode()
        assert key.secret in body
        assert key.key_id in body
        assert "no-store" in response["Cache-Control"]

        change = admin_client.get(
            f"/django-admin/embed/prairielearnkey/{key.id}/change/"
        )
        assert change.status_code == 200
        assert key.secret not in change.content.decode()
        listing = admin_client.get("/django-admin/embed/prairielearnkey/")
        assert key.secret not in listing.content.decode()

    def test_integration_origins_are_validated(self, admin_client):
        from purplex.embed.models import PrairieLearnIntegration

        response = admin_client.post(
            "/django-admin/embed/prairielearnintegration/add/",
            {"name": "x", "allowed_origins": "http://evil.example", "active": "on"},
        )
        assert response.status_code == 200  # form redisplayed with an error
        assert not PrairieLearnIntegration.objects.filter(name="x").exists()
        response = admin_client.post(
            "/django-admin/embed/prairielearnintegration/add/",
            {
                "name": "y",
                "allowed_origins": "https://us.prairielearn.com\nhttp://localhost:3000",
                "active": "on",
            },
        )
        assert response.status_code == 302
        assert PrairieLearnIntegration.objects.get(name="y").origins == [
            "https://us.prairielearn.com",
            "http://localhost:3000",
        ]

    def test_pl_embed_needs_an_integration(self, enabled):
        from django.core.exceptions import ValidationError

        embed = EmbedFactory.build(mode="pl", pl_integration=None)
        with pytest.raises(ValidationError):
            embed.clean()
        demo = EmbedFactory.build(
            mode="demo", pl_integration=PrairieLearnIntegrationFactory()
        )
        with pytest.raises(ValidationError):
            demo.clean()
