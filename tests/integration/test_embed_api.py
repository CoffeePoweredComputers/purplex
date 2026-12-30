"""Embed visitor sessions, EmbedAuthentication and the scope gate, via the API."""

from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from rest_framework.test import APIClient

from purplex.embed.services import token_service
from purplex.problems_app.tasks.pipeline import execute_debug_fix_pipeline
from purplex.submissions.models import Submission
from purplex.users_app.models import AccountKind, ConsentMethod, UserConsent
from purplex.users_app.services.authentication_service import AuthenticationService
from tests.embed_helpers import embed_client, visitor
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    EmbedFactory,
    LtiEmbedFactory,
    PrairieLearnEmbedFactory,
    ProbeableCodeProblemFactory,
    ProblemSetMembershipFactory,
    TestCaseFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

SESSION_URL = "/api/embed/session/"
CONSENT_URL = "/api/embed/consent/"
PROBLEM_URL = "/api/embed/problem/"
SUBMIT_URL = "/api/submit/"
FIXED_CODE = "def add(a, b):\n    return a + b"


@pytest.fixture
def enabled(settings):
    settings.DEMO_EMBED_ENABLED = True


@pytest.fixture
def healthy_queue():
    with patch(
        "purplex.embed.services.session_service.demo_queue_is_healthy",
        return_value=True,
    ) as guard:
        yield guard


@pytest.fixture
def queued():
    """The debug-fix pipeline's apply_async, recorded instead of run."""
    with patch.object(execute_debug_fix_pipeline, "apply_async") as apply_async:
        apply_async.return_value.id = "task-id"
        yield apply_async


def _normal_submit():
    """A normal (non-embed) user's debug-fix submission in a problem set."""
    membership = ProblemSetMembershipFactory(problem=DebugFixProblemFactory())
    client = APIClient()
    client.force_authenticate(UserProfileFactory().user)
    return client.post(
        SUBMIT_URL,
        {
            "problem_slug": membership.problem.slug,
            "problem_set_slug": membership.problem_set.slug,
            "raw_input": FIXED_CODE,
        },
        format="json",
    )


# ─── POST /api/embed/session/ ──────────────────────────────────────


@pytest.mark.usefixtures("healthy_queue", "demo_counters")
class TestSessionEndpoint:
    def test_flag_off_is_404(self, settings):
        settings.DEMO_EMBED_ENABLED = False
        embed = EmbedFactory()
        response = APIClient().post(
            SESSION_URL, {"public_id": embed.public_id}, format="json"
        )
        assert response.status_code == 404

    @pytest.mark.parametrize("mode", ["demo", "splice"])
    def test_creates_a_throwaway_demo_user_and_token(self, enabled, mode):
        """A SPLICE visitor is an anonymous demo visitor too: SPLICE gives no
        signed identity, so its account is a demo account (purged, never
        exported)."""
        embed = EmbedFactory(mode=mode)
        response = APIClient().post(
            SESSION_URL, {"public_id": embed.public_id}, format="json"
        )

        assert response.status_code == 201
        assert response.data["expires_in"] == 7200
        assert response.data["problem_slug"] == embed.problem.slug
        claims = token_service.decode(response.data["token"])
        assert claims["embed"] == embed.public_id
        assert claims["scope"]["problem"] == embed.problem.slug
        assert claims["scope"]["mode"] == mode

        user = User.objects.get(pk=int(claims["sub"]))
        assert user.profile.account_kind == AccountKind.DEMO
        assert user.profile.firebase_uid.startswith("demo:")
        assert not user.has_usable_password()
        assert user.email.endswith("@demo.invalid")
        assert "sessionid" not in response.cookies
        assert Session.objects.count() == 0

    def test_two_visitors_get_two_users(self, enabled):
        """auth_user.email is unique: placeholders must not collide."""
        embed = EmbedFactory()
        tokens = [
            APIClient()
            .post(SESSION_URL, {"public_id": embed.public_id}, format="json")
            .data["token"]
            for _ in range(2)
        ]
        subs = {token_service.decode(t)["sub"] for t in tokens}
        assert len(subs) == 2

    @pytest.mark.parametrize("mode", ["demo", "splice"])
    @pytest.mark.parametrize("language", ["en", "es", "hi", "te", "zh", "mi"])
    def test_language_becomes_the_visitor_language_preference(
        self, enabled, mode, language
    ):
        """The EiPL pipeline reads language_preference for its AI output."""
        embed = EmbedFactory(mode=mode)
        response = APIClient().post(
            SESSION_URL,
            {"public_id": embed.public_id, "language": language},
            format="json",
        )
        assert response.status_code == 201
        claims = token_service.decode(response.data["token"])
        user = User.objects.get(pk=int(claims["sub"]))
        assert user.profile.language_preference == language

    @pytest.mark.parametrize("body", [{}, {"language": None}, {"language": ""}])
    def test_absent_language_is_english(self, enabled, body):
        embed = EmbedFactory()
        response = APIClient().post(
            SESSION_URL, {"public_id": embed.public_id, **body}, format="json"
        )
        assert response.status_code == 201
        claims = token_service.decode(response.data["token"])
        assert User.objects.get(pk=int(claims["sub"])).profile.language_preference == (
            "en"
        )

    @pytest.mark.parametrize("language", ["fr", "ES", "es-MX", "xx", 5, ["es"]])
    def test_unsupported_language_is_400_and_creates_no_visitor(
        self, enabled, language
    ):
        """Refused, not silently replaced: "fr" is a valid profile language
        but not one the embed offers."""
        embed = EmbedFactory()
        users_before = User.objects.count()
        response = APIClient().post(
            SESSION_URL,
            {"public_id": embed.public_id, "language": language},
            format="json",
        )
        assert response.status_code == 400
        assert response.data["code"] == "validation_error"
        assert User.objects.count() == users_before

    @pytest.mark.parametrize(
        "body", [{"public_id": "nope"}, {}, {"public_id": ["x"]}, {"public_id": 5}]
    )
    def test_unknown_or_malformed_id_is_404(self, enabled, body):
        response = APIClient().post(SESSION_URL, body, format="json")
        assert response.status_code == 404

    def test_inactive_embed_is_404(self, enabled):
        embed = EmbedFactory(active=False)
        response = APIClient().post(
            SESSION_URL, {"public_id": embed.public_id}, format="json"
        )
        assert response.status_code == 404

    @pytest.mark.parametrize("factory", [PrairieLearnEmbedFactory, LtiEmbedFactory])
    def test_identified_embed_of_a_switched_off_mode_is_404(self, enabled, factory):
        """No anonymous visit instead: DEMO_EMBED_ENABLED alone opens neither."""
        embed = factory()
        response = APIClient().post(
            SESSION_URL, {"public_id": embed.public_id}, format="json"
        )
        assert response.status_code == 404

    def test_unhealthy_demo_queue_is_503(self, enabled, healthy_queue):
        healthy_queue.return_value = False
        embed = EmbedFactory()
        response = APIClient().post(
            SESSION_URL, {"public_id": embed.public_id}, format="json"
        )
        assert response.status_code == 503
        assert response.data["code"] == "demo_unavailable"

    def test_per_ip_session_cap_is_429(self, enabled, settings):
        settings.DEMO_SESSIONS_PER_IP_PER_HOUR = 2
        embed = EmbedFactory()
        client = APIClient()
        statuses = [
            client.post(
                SESSION_URL,
                {"public_id": embed.public_id},
                format="json",
                REMOTE_ADDR="198.51.100.7",
            ).status_code
            for _ in range(3)
        ]
        assert statuses == [201, 201, 429]
        # Another address is unaffected.
        other = client.post(
            SESSION_URL,
            {"public_id": embed.public_id},
            format="json",
            REMOTE_ADDR="198.51.100.8",
        )
        assert other.status_code == 201

    def test_cap_response_is_machine_readable(self, enabled, settings):
        settings.DEMO_SESSIONS_PER_IP_PER_HOUR = 0
        embed = EmbedFactory()
        response = APIClient().post(
            SESSION_URL, {"public_id": embed.public_id}, format="json"
        )
        assert response.status_code == 429
        assert response.data["code"] == "demo_limit_reached"
        assert response.data["limit"] == "ip_sessions"

    def test_oversized_body_is_413(self, enabled):
        embed = EmbedFactory()
        response = APIClient().post(
            SESSION_URL,
            {"public_id": embed.public_id, "pad": "x" * 7000},
            format="json",
        )
        assert response.status_code == 413

    @pytest.mark.parametrize("method", ["get", "put", "patch", "delete"])
    def test_only_post(self, enabled, method):
        assert getattr(APIClient(), method)(SESSION_URL).status_code == 405

    def test_csrf_exempt_and_ignores_cookies_and_credentials(self, enabled):
        embed = EmbedFactory()
        client = APIClient(enforce_csrf_checks=True)
        client.credentials(HTTP_AUTHORIZATION="Embed expired-or-garbage")
        response = client.post(
            SESSION_URL, {"public_id": embed.public_id}, format="json"
        )
        assert response.status_code == 201

    def test_redis_down_fails_closed(self, enabled):
        import redis

        embed = EmbedFactory()
        broken = redis.Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2)
        with patch(
            "purplex.embed.services.demo_limits.get_rate_limit_client",
            return_value=broken,
        ):
            response = APIClient().post(
                SESSION_URL, {"public_id": embed.public_id}, format="json"
            )
        assert response.status_code == 503
        assert response.data["code"] == "demo_unavailable"
        assert not User.objects.filter(profile__account_kind=AccountKind.DEMO).exists()


# ─── EmbedAuthentication through the API ──────────────────────────


class TestEmbedAuthentication:
    def test_valid_token_reaches_its_problem(self, enabled):
        embed = EmbedFactory()
        _, token = visitor(embed)
        response = embed_client(token).get(PROBLEM_URL)
        assert response.status_code == 200
        assert response.data["slug"] == embed.problem.slug

    def test_request_auth_is_the_embed_scope(self, enabled):
        from purplex.embed.services.session_service import EmbedScope
        from purplex.embed.views import EmbedProblemView

        embed = EmbedFactory()
        user, token = visitor(embed)
        seen = {}
        original = EmbedProblemView.get

        def spy(view, request):
            seen["user"], seen["auth"] = request.user, request.auth
            return original(view, request)

        with patch.object(EmbedProblemView, "get", spy):
            embed_client(token).get(PROBLEM_URL)
        assert seen["user"] == user
        assert isinstance(seen["auth"], EmbedScope)
        assert seen["auth"].problem_slug == embed.problem.slug

    def test_flag_off_refuses_embed_tokens(self, settings):
        settings.DEMO_EMBED_ENABLED = False
        embed = EmbedFactory()
        _, token = visitor(embed)
        response = embed_client(token).get(PROBLEM_URL)
        assert response.status_code == 404

    def test_expired_token_is_401(self, enabled, settings):
        embed = EmbedFactory()
        settings.EMBED_TOKEN_TTL_SECONDS = -1
        _, token = visitor(embed)
        response = embed_client(token).get(PROBLEM_URL)
        assert response.status_code == 401
        assert response.json()["code"] == "invalid_token"

    def test_tampered_token_is_401(self, enabled):
        embed = EmbedFactory()
        _, token = visitor(embed)
        response = embed_client(token[:-3] + "abc").get(PROBLEM_URL)
        assert response.status_code == 401

    def test_wrong_secret_is_401(self, enabled, settings):
        embed = EmbedFactory()
        settings.EMBED_TOKEN_SECRET = "first"  # pragma: allowlist secret
        _, token = visitor(embed)
        settings.EMBED_TOKEN_SECRET = "second"  # pragma: allowlist secret
        response = embed_client(token).get(PROBLEM_URL)
        assert response.status_code == 401

    def test_inactive_embed_is_401(self, enabled):
        embed = EmbedFactory()
        _, token = visitor(embed)
        embed.active = False
        embed.save()
        response = embed_client(token).get(PROBLEM_URL)
        assert response.status_code == 401

    def test_deleted_user_is_401(self, enabled):
        embed = EmbedFactory()
        user, token = visitor(embed)
        user.delete()
        response = embed_client(token).get(PROBLEM_URL)
        assert response.status_code == 401

    def test_malformed_header_is_refused(self, enabled):
        EmbedFactory()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Embed")
        response = client.get(PROBLEM_URL)
        assert response.status_code == 401

    def test_bearer_auth_is_unaffected(self, enabled):
        """Normal users: an unauthenticated request is still 403, not 401."""
        response = APIClient().get("/api/problems/")
        assert response.status_code == 403

    def test_without_the_gate_an_embed_header_is_refused(self, enabled):
        """EmbedAuthentication does not verify tokens itself: no gate, no auth."""
        from rest_framework.exceptions import AuthenticationFailed
        from rest_framework.request import Request
        from rest_framework.test import APIRequestFactory

        from purplex.embed.authentication import EmbedAuthentication

        embed = EmbedFactory()
        _, token = visitor(embed)
        request = Request(
            APIRequestFactory().get("/", HTTP_AUTHORIZATION=f"Embed {token}")
        )
        with pytest.raises(AuthenticationFailed):
            EmbedAuthentication().authenticate(request)


# ─── Scope: every allowlisted endpoint, for another problem ───────


SCOPED_ENDPOINTS = [
    ("get", "/api/problems/{slug}/hints/"),
    ("get", "/api/problems/{slug}/hints/variable_fade/"),
    ("post", "/api/problems/{slug}/probe/"),
    ("get", "/api/problems/{slug}/probe/status/"),
    ("get", "/api/problems/{slug}/probe/history/"),
    ("post", "/api/problems/{slug}/test-counterexample/"),
]


class TestScope:
    @pytest.mark.parametrize("mode", ["demo", "splice"])
    @pytest.mark.parametrize(("method", "template"), SCOPED_ENDPOINTS)
    def test_another_problem_is_403(self, enabled, method, template, mode):
        embed = EmbedFactory(problem=ProbeableCodeProblemFactory(), mode=mode)
        other = ProbeableCodeProblemFactory()
        _, token = visitor(embed)
        response = getattr(embed_client(token), method)(
            template.format(slug=other.slug), {}, format="json"
        )
        assert response.status_code == 403
        assert response.json()["code"] == "embed_scope"

    @pytest.mark.parametrize(("method", "template"), SCOPED_ENDPOINTS)
    def test_own_problem_passes_the_gate(self, enabled, method, template):
        embed = EmbedFactory(problem=ProbeableCodeProblemFactory())
        _, token = visitor(embed)
        with patch("purplex.embed.services.demo_limits.count_probe"):
            response = getattr(embed_client(token), method)(
                template.format(slug=embed.problem.slug), {}, format="json"
            )
        # Whatever the view answers, it was not the gate refusing.
        body = response.json() if response.content else {}
        assert body.get("code") not in ("embed_scope", "invalid_token")
        assert response.status_code != 401

    @pytest.mark.parametrize(
        "template", ["/api/problems/{slug}/", "/api/last-submission/{slug}/"]
    )
    @pytest.mark.parametrize(
        "factory", [ProbeableCodeProblemFactory, DebugFixProblemFactory]
    )
    def test_own_problem_detail_and_last_submission_are_403(
        self, enabled, template, factory
    ):
        """problem_detail sends the reference solution (the probe oracle, the
        Debug-fix answer); the embed page reads its problem from
        /api/embed/problem/ instead, which leaves it out."""
        embed = EmbedFactory(problem=factory())
        _, token = visitor(embed)
        response = embed_client(token).get(template.format(slug=embed.problem.slug))
        assert response.status_code == 403
        assert response.json()["code"] == "embed_scope"
        assert embed.problem.reference_solution not in response.content.decode()

    def test_submit_to_another_problem_is_400(self, enabled):
        embed = EmbedFactory()
        other = DebugFixProblemFactory()
        _, token = visitor(embed)
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": other.slug, "raw_input": FIXED_CODE},
            format="json",
        )
        assert response.status_code == 400
        assert response.data["code"] == "embed_scope"
        assert Submission.objects.count() == 0

    @pytest.mark.parametrize(
        "extra", [{"course_id": "C1"}, {"problem_set_slug": "some-set"}]
    )
    def test_submit_with_course_or_problem_set_is_400(self, enabled, extra):
        embed = EmbedFactory()
        _, token = visitor(embed)
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": FIXED_CODE, **extra},
            format="json",
        )
        assert response.status_code == 400
        assert Submission.objects.count() == 0

    def test_submit_input_over_4kb_is_413(self, enabled):
        embed = EmbedFactory()
        _, token = visitor(embed)
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": "#" * 4097},
            format="json",
        )
        assert response.status_code == 413
        assert response.data["code"] == "input_too_large"
        assert Submission.objects.count() == 0

    def test_sse_token_of_a_visitor_only_opens_task_streams(self, enabled):
        """PurplexAuthentication accepts SSE tokens on any DRF view; a demo
        visitor's must not become a way around the embed scope."""
        embed = EmbedFactory()
        user, _ = visitor(embed)
        sse_token = AuthenticationService.create_sse_session(user)
        response = APIClient().get(
            f"/api/problems/{embed.problem.slug}/", {"sse_token": sse_token}
        )
        assert response.status_code == 403
        response = APIClient().get("/api/progress/", HTTP_X_SSE_TOKEN=sse_token)
        assert response.status_code == 403

    def test_sse_token_of_a_normal_user_is_unaffected(self, enabled):
        user = UserProfileFactory().user
        sse_token = AuthenticationService.create_sse_session(user)
        response = APIClient().get("/api/problems/", {"sse_token": sse_token})
        assert response.status_code == 200


# ─── Submit routing and session writes ────────────────────────────


@pytest.mark.usefixtures("demo_counters", "healthy_queue")
class TestSubmitRouting:
    @pytest.mark.parametrize("mode", ["demo", "splice"])
    def test_embed_submission_goes_to_the_demo_queue(self, enabled, queued, mode):
        embed = EmbedFactory(mode=mode)
        user, token = visitor(embed)
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": FIXED_CODE},
            format="json",
        )
        assert response.status_code == 202, response.data
        assert queued.call_args.kwargs["queue"] == "demo"
        submission = Submission.objects.get()
        assert submission.user == user
        assert submission.course is None
        assert submission.problem_set == embed.problem_set

    def test_normal_submission_goes_to_the_default_queue(self, enabled, queued):
        response = _normal_submit()
        assert response.status_code == 202
        assert "queue" not in queued.call_args.kwargs

    def test_embed_submission_writes_no_session(self, enabled, queued):
        embed = EmbedFactory()
        _, token = visitor(embed)
        response = embed_client(token).post(
            SUBMIT_URL,
            {"problem_slug": embed.problem.slug, "raw_input": FIXED_CODE},
            format="json",
        )
        assert response.status_code == 202
        assert Session.objects.count() == 0
        assert "sessionid" not in response.cookies

    def test_normal_submission_still_writes_its_session(self, enabled, queued):
        """Unchanged for normal users (nothing reads it, but out of scope)."""
        assert _normal_submit().status_code == 202
        assert Session.objects.count() == 1

    def test_unhealthy_demo_queue_is_503_and_no_row(self, enabled, queued):
        embed = EmbedFactory()
        _, token = visitor(embed)
        with patch(
            "purplex.embed.services.session_service.demo_queue_is_healthy",
            return_value=False,
        ):
            response = embed_client(token).post(
                SUBMIT_URL,
                {"problem_slug": embed.problem.slug, "raw_input": FIXED_CODE},
                format="json",
            )
        assert response.status_code == 503
        assert Submission.objects.count() == 0
        queued.assert_not_called()


# ─── POST /api/embed/consent/ ──────────────────────────────────────


class TestConsentEndpoint:
    def test_records_ai_processing_in_app(self, enabled):
        embed = EmbedFactory()
        user, token = visitor(embed)
        response = embed_client(token).post(CONSENT_URL)
        assert response.status_code == 201
        consent = UserConsent.objects.get(user=user)
        assert consent.consent_type == "ai_processing"
        assert consent.consent_method == ConsentMethod.IN_APP
        assert consent.granted

    def test_records_nothing_else_whatever_the_body(self, enabled):
        embed = EmbedFactory()
        user, token = visitor(embed)
        embed_client(token).post(
            CONSENT_URL, {"consent_type": "research_use"}, format="json"
        )
        assert list(
            UserConsent.objects.filter(user=user).values_list("consent_type", flat=True)
        ) == ["ai_processing"]

    def test_normal_users_are_refused(self, enabled):
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        assert client.post(CONSENT_URL).status_code == 403

    def test_flag_off_is_404(self, settings):
        settings.DEMO_EMBED_ENABLED = False
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        assert client.post(CONSENT_URL).status_code == 404

    def test_general_consent_endpoint_is_not_reachable(self, enabled):
        embed = EmbedFactory()
        _, token = visitor(embed)
        response = embed_client(token).post(
            "/api/users/me/consents/",
            {"consent_type": "research_use", "consent_method": "in_app"},
            format="json",
        )
        assert response.status_code == 403


# ─── GET /api/embed/problem/ ───────────────────────────────────────


class TestProblemEndpoint:
    def test_sends_the_problem_with_its_handler_configs(self, enabled):
        embed = EmbedFactory(problem=EiplProblemFactory())
        TestCaseFactory(problem=embed.problem, expected_output=11)
        TestCaseFactory(problem=embed.problem, expected_output=99, is_hidden=True)
        _, token = visitor(embed)
        response = embed_client(token).get(PROBLEM_URL)
        assert response.status_code == 200
        data = response.json()
        assert data["slug"] == embed.problem.slug
        assert data["problem_type"] == "eipl"
        for config in ("display_config", "input_config", "feedback_config"):
            assert isinstance(data[config], dict), config
        assert data["reference_solution"] == embed.problem.reference_solution
        assert [tc["expected_output"] for tc in data["test_cases"]] == [11]

    def test_redacts_like_the_problem_set_view(self, enabled):
        """A Debug-fix fix is the answer: not sent, as for students."""
        embed = EmbedFactory()
        _, token = visitor(embed)
        data = embed_client(token).get(PROBLEM_URL).json()
        assert data["slug"] == embed.problem.slug
        assert data["reference_solution"] is None

    def test_inactive_problem_is_404(self, enabled):
        embed = EmbedFactory(problem=EiplProblemFactory())
        _, token = visitor(embed)
        embed.problem.is_active = False
        embed.problem.save()
        assert embed_client(token).get(PROBLEM_URL).status_code == 404

    def test_normal_users_are_refused(self, enabled):
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        assert client.get(PROBLEM_URL).status_code == 403

    def test_flag_off_is_404(self, settings):
        settings.DEMO_EMBED_ENABLED = False
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        assert client.get(PROBLEM_URL).status_code == 404

    def test_programming_language_metadata_is_reachable(self, enabled):
        _, token = visitor(EmbedFactory())
        response = embed_client(token).get("/api/programming-languages/")
        assert response.status_code == 200
        assert "languages" in response.json()
