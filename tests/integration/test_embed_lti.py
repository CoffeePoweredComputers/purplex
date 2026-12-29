"""LTI embeds: login, launch and session, identified accounts, consent,
submissions, what a platform may see and frame, and what is never logged."""

import base64
import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from csp.constants import HEADER
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.utils import timezone
from rest_framework.test import APIClient

from purplex.embed import views
from purplex.embed.models import (
    LtiAccount,
    LtiLaunch,
    LtiResourceLink,
    LtiSubmission,
)
from purplex.embed.services import token_service
from purplex.problems_app.tasks.pipeline import execute_debug_fix_pipeline
from purplex.submissions.models import Submission
from purplex.submissions.repositories import SubmissionRepository
from purplex.users_app.models import AccountKind, UserConsent
from purplex.users_app.services.data_deletion_service import DataDeletionService
from purplex.users_app.services.data_export_service import DataExportService
from tests.embed_helpers import embed_client
from tests.factories import (
    CodeVariationFactory,
    DebugFixProblemFactory,
    EiplProblemFactory,
    EmbedFactory,
    LtiDeploymentFactory,
    LtiEmbedFactory,
    LtiLaunchFactory,
    LtiRegistrationFactory,
    LtiSubmissionFactory,
    SubmissionFactory,
    UserFactory,
    UserProfileFactory,
)
from tests.lti_platform import (
    INSTRUCTOR,
    LAUNCH_URL,
    LEARNER,
    LOGIN_URL,
    MEMBERSHIP,
    SCORE_SCOPE,
    SESSION_URL,
    TOOL_URL,
    fragment,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

CONSENT_URL = "/api/embed/consent/"
PROBLEM_URL = "/api/embed/problem/"
LAST_URL = "/api/embed/last-submission/"
SCORE_URL = "/api/embed/score/"
SUBMIT_URL = "/api/submit/"
FIXED_CODE = "def add(a, b):\n    return a + b"
CANVAS = "https://canvas.example.edu"


@pytest.fixture(autouse=True)
def built_page(tmp_path, monkeypatch):
    """A built embed page (CI does not build the frontend)."""
    page = tmp_path / "embed.html"
    page.write_text("<!doctype html><html><head></head><body></body></html>")
    monkeypatch.setattr(views, "BUILT_PAGE", page)


@pytest.fixture
def embed(lti_platform):
    return lti_platform.embed()


@pytest.fixture
def queued():
    with patch.object(execute_debug_fix_pipeline, "apply_async") as apply_async:
        apply_async.return_value.id = "task-id"
        yield apply_async


@pytest.fixture
def no_demo_machinery():
    """Fail the test if any demo cap, counter or queue guard is consulted."""
    boom = AssertionError("demo machinery used for an identified visitor")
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


def framed_by(response) -> list[str]:
    """The frame-ancestors of the response's enforced policy."""
    for directive in response[HEADER].split(";"):
        name, *values = directive.split()
        if name == "frame-ancestors":
            return values
    return []


def assert_refused(response, status: int, error: str, frames: list[str]):
    """The embed page saying so, framed by ``frames`` only."""
    assert response.status_code == status
    html = response.content.decode()
    assert '<meta name="purplex-embed-mode" content="lti">' in html
    assert f'<meta name="purplex-embed-error" content="{error}">' in html
    assert framed_by(response) == frames
    assert LtiLaunch.objects.count() == 0
    assert LtiAccount.objects.count() == 0


# ─── 1. Login ──────────────────────────────────────────────────────


class TestLogin:
    @pytest.mark.parametrize("method", ["get", "post"])
    def test_sends_the_browser_to_the_platform(self, lti_platform, method):
        login = lti_platform.login(method=method)

        assert login.authorize_url.startswith(
            "https://sso.example.edu/api/lti/authorize_redirect?"
        )
        assert {**login.query, "state": "", "nonce": ""} == {
            "scope": "openid",
            "response_type": "id_token",
            "response_mode": "form_post",
            "prompt": "none",
            "client_id": lti_platform.registration.client_id,
            "redirect_uri": f"{TOOL_URL}{LAUNCH_URL}",
            "login_hint": "hint",
            "lti_message_hint": "message-hint",
            "state": "",
            "nonce": "",
        }
        assert login.query["state"] == login.state
        assert login.platform_origin == "https://sso.example.edu"
        assert login.storage_target == "post_message_forwarding"

    def test_every_login_has_its_own_state_and_nonce(self, lti_platform):
        first, second = lti_platform.login(), lti_platform.login()
        assert first.state != second.state
        assert first.nonce != second.nonce
        assert first.storage_key != second.storage_key
        assert first.cookie.keys() != second.cookie.keys()

    def test_the_cookie_is_the_course_pages_own_and_holds_no_state(self, lti_platform):
        login = lti_platform.login()
        header = login.response["Set-Cookie"]
        attributes = {part.strip() for part in header.split(";")[1:]}
        assert attributes == {
            f"Path={SESSION_URL}",
            "Max-Age=600",
            "Secure",
            "HttpOnly",
            "SameSite=None",
            "Partitioned",
        }
        assert login.state not in header

    def test_the_page_runs_one_script_and_only_the_platform_frames_it(
        self, lti_platform
    ):
        response = lti_platform.login().response
        assert "X-Frame-Options" not in response
        assert "no-store" in response["Cache-Control"]
        policy = dict(
            directive.split(maxsplit=1)
            for directive in map(str.strip, response[HEADER].split(";"))
        )
        assert policy == {
            "default-src": "'none'",
            "script-src": "'self'",
            "frame-ancestors": CANVAS,
        }

    def test_values_are_escaped_in_the_page(self, lti_platform):
        hint = '"><script>alert(1)</script>'
        login = lti_platform.login(login_hint=hint)
        assert login.query["login_hint"] == hint
        assert b"<script>alert" not in login.response.content

    @pytest.mark.parametrize("target", [None, "", 'a"b', "x" * 65, "a b"])
    def test_without_a_usable_storage_frame_it_still_works(self, lti_platform, target):
        assert lti_platform.login(lti_storage_target=target).storage_target == ""

    def test_an_authorization_url_with_a_query_keeps_it(self, lti_platform):
        registration = lti_platform.registration
        registration.auth_login_url = "https://sso.example.edu/authorize?tenant=7"
        registration.save()
        assert lti_platform.login().query["tenant"] == "7"

    @pytest.mark.parametrize(
        "params",
        [
            {"iss": "https://other.example.edu"},
            {"client_id": "unknown"},
            {"client_id": None},
            {"iss": None},
            {"client_id": "a\x00b"},
        ],
    )
    def test_unknown_platform_is_refused_and_framed_by_nobody(
        self, lti_platform, settings, params
    ):
        settings.X_FRAME_OPTIONS = "DENY"  # as in production
        response = lti_platform.login_response(**params)
        assert_refused(response, 403, "launch", ["'none'"])
        assert response["X-Frame-Options"] == "DENY"
        assert "Set-Cookie" not in response

    def test_inactive_registration_is_refused(self, lti_platform):
        lti_platform.registration.active = False
        lti_platform.registration.save()
        assert_refused(lti_platform.login_response(), 403, "launch", ["'none'"])

    @pytest.mark.parametrize(
        "params", [{"login_hint": None}, {"lti_message_hint": "x" * 9000}]
    )
    def test_missing_or_huge_hint_is_refused(self, lti_platform, params):
        response = lti_platform.login_response(**params)
        assert_refused(response, 403, "launch", [CANVAS])

    @pytest.mark.parametrize("flag", ["DEMO_EMBED_ENABLED", "LTI_EMBED_ENABLED"])
    def test_flag_off_is_404(self, lti_platform, settings, flag):
        setattr(settings, flag, False)
        assert lti_platform.login_response().status_code == 404

    def test_other_methods_are_refused(self, lti_platform):
        assert APIClient().put(LOGIN_URL).status_code == 405


# ─── 2. Launch ─────────────────────────────────────────────────────


class TestLaunch:
    def test_verified_launch_goes_to_the_embed_with_a_one_time_code(
        self, lti_platform, embed
    ):
        login, response = lti_platform.launch(embed)

        assert response.status_code == 303
        address, _, _ = response["Location"].partition("#")
        assert address == f"/embed/{embed.public_id}/"
        passed_on = fragment(response)
        assert passed_on.keys() == {"lti", "target", "key"}
        assert passed_on["target"] == "post_message_forwarding"
        assert passed_on["key"] == login.storage_key
        # Neither the state nor the id_token is in the address.
        assert login.state not in response["Location"]
        assert "no-store" in response["Cache-Control"]

        launch = LtiLaunch.objects.get()
        assert launch.embed == embed
        assert launch.nonce == login.nonce
        assert launch.is_learner
        assert launch.code_used_at is None
        # Only hashes of the code and the state are kept.
        assert passed_on["lti"] not in (launch.code_hash, launch.state_hash)
        assert launch.account.registration == lti_platform.registration
        link = launch.resource_link
        assert link.deployment == lti_platform.deployment
        assert (link.resource_link_id, link.embed) == ("link-1", embed)
        assert launch.lineitem_url == f"{CANVAS}/api/lti/courses/1/line_items/2"
        assert launch.scopes == [SCORE_SCOPE]

    def test_only_the_options_of_an_embed_address_are_passed_on(
        self, lti_platform, embed
    ):
        target = (
            f"{TOOL_URL}/embed/{embed.public_id}/"
            "?theme=light&lang=es&height=400&next=https://evil.example"
        )
        _, response = lti_platform.launch(embed, target_link_uri=target)
        address = response["Location"].partition("#")[0]
        assert address == (f"/embed/{embed.public_id}/?theme=light&lang=es&height=400")

    def test_a_replayed_id_token_is_refused(self, lti_platform, embed):
        login = lti_platform.login()
        id_token = lti_platform.sign(lti_platform.claims(embed, login.nonce))
        assert lti_platform.post_launch(login, id_token).status_code == 303
        again = lti_platform.post_launch(login, id_token)
        assert again.status_code == 403
        assert LtiLaunch.objects.count() == 1

    def test_an_id_token_of_another_login_is_refused(self, lti_platform, embed):
        login, other = lti_platform.login(), lti_platform.login()
        id_token = lti_platform.sign(lti_platform.claims(embed, other.nonce))
        response = lti_platform.post_launch(login, id_token)
        assert_refused(response, 403, "launch", [CANVAS])

    @pytest.mark.parametrize("state", ["", "junk", "tampered"])
    def test_a_forged_state_is_refused_and_framed_by_nobody(
        self, lti_platform, embed, state
    ):
        login = lti_platform.login()
        id_token = lti_platform.sign(lti_platform.claims(embed, login.nonce))
        if state == "tampered":
            state = login.state[:-4] + "AAAA"
        response = APIClient().post(LAUNCH_URL, {"state": state, "id_token": id_token})
        assert_refused(response, 403, "launch", ["'none'"])

    def test_an_expired_login_is_refused_inside_the_course_page(
        self, lti_platform, embed
    ):
        with patch("purplex.embed.services.lti_oidc.STATE_TTL_SECONDS", -1):
            login = lti_platform.login()
        id_token = lti_platform.sign(lti_platform.claims(embed, login.nonce))
        response = lti_platform.post_launch(login, id_token)
        assert_refused(response, 403, "launch", [CANVAS])

    @pytest.mark.parametrize(
        "changes",
        [
            {"aud": "another-tool"},
            {"iss": "https://evil.example"},
            {"exp": 1},
            {"message_type": "LtiDeepLinkingRequest"},
            {"deployment_id": "unknown"},
            {"sub": None},
            {"target_link_uri": "https://evil.example/embed/x/"},
            {"target_link_uri": f"{TOOL_URL}/admin/"},
            {"target_link_uri": f"{TOOL_URL}/embed/"},
            {"target_link_uri": None},
            {"target_link_uri": "https://[bad"},
        ],
    )
    def test_a_launch_that_does_not_verify_is_refused(
        self, lti_platform, embed, changes
    ):
        _, response = lti_platform.launch(embed, **changes)
        assert_refused(response, 403, "launch", [CANVAS])

    def test_an_inactive_deployment_is_refused(self, lti_platform, embed):
        lti_platform.deployment.active = False
        lti_platform.deployment.save()
        _, response = lti_platform.launch(embed)
        assert_refused(response, 403, "launch", [CANVAS])

    def test_a_deployment_of_another_registration_is_refused(self, lti_platform, embed):
        other = LtiDeploymentFactory()
        _, response = lti_platform.launch(embed, deployment_id=other.deployment_id)
        assert_refused(response, 403, "launch", [CANVAS])

    def test_an_embed_that_is_not_this_registrations_is_not_found(self, lti_platform):
        for other in (LtiEmbedFactory(), EmbedFactory()):
            _, response = lti_platform.launch(other)
            assert_refused(response, 404, "notFound", [CANVAS])

    def test_an_inactive_embed_is_not_found(self, lti_platform):
        _, response = lti_platform.launch(lti_platform.embed(active=False))
        assert_refused(response, 404, "notFound", [CANVAS])

    def test_a_deactivated_account_is_refused(self, lti_platform, embed):
        user, _ = lti_platform.visitor(embed)
        user.is_active = False
        user.save()
        _, response = lti_platform.launch(embed)
        assert response.status_code == 403
        assert LtiLaunch.objects.count() == 1

    def test_what_the_platform_says_instead_of_a_launch_is_logged(
        self, lti_platform, embed, logs
    ):
        """Canvas answers login_required when its own cookies are blocked."""
        login = lti_platform.login()
        response = APIClient().post(
            LAUNCH_URL, {"state": login.state, "error": "login_required"}
        )
        assert_refused(response, 403, "launch", [CANVAS])
        assert "login_required" in logs.text

    def test_registration_switched_off_during_the_launch(self, lti_platform, embed):
        login = lti_platform.login()
        id_token = lti_platform.sign(lti_platform.claims(embed, login.nonce))
        lti_platform.registration.active = False
        lti_platform.registration.save()
        assert_refused(
            lti_platform.post_launch(login, id_token), 403, "launch", ["'none'"]
        )

    def test_flag_off_is_404(self, lti_platform, embed, settings):
        login = lti_platform.login()
        settings.LTI_EMBED_ENABLED = False
        assert lti_platform.post_launch(login, "x").status_code == 404

    def test_get_is_405(self, lti_platform):
        assert APIClient().get(LAUNCH_URL).status_code == 405


class TestResourceLink:
    def test_every_launch_updates_the_link(self, lti_platform, embed):
        lti_platform.launch(embed)
        other = lti_platform.embed()
        lti_platform.launch(other)
        assert LtiResourceLink.objects.get().embed == other
        assert {launch.embed for launch in LtiLaunch.objects.all()} == {embed, other}

    @pytest.mark.parametrize(
        ("ags", "expected"),
        [
            (None, ("", [])),
            ({"scope": [SCORE_SCOPE]}, ("", [SCORE_SCOPE])),
            (
                {"scope": [], "lineitem": f"{CANVAS}/line_items/9"},
                (f"{CANVAS}/line_items/9", []),
            ),
        ],
    )
    def test_a_launch_keeps_what_it_says_itself_about_its_gradebook_column(
        self, lti_platform, embed, ags, expected
    ):
        """Work is credited only when its own launch names a column and allows
        scores: an earlier launch of the link must not fill the gap."""
        lti_platform.launch(embed)
        lti_platform.launch(embed, ags=ags)
        latest = LtiLaunch.objects.first()
        assert (latest.lineitem_url, latest.scopes) == expected

    def test_the_same_link_id_in_another_deployment_is_another_link(
        self, lti_platform, embed
    ):
        lti_platform.launch(embed)
        lti_platform.deployment = LtiDeploymentFactory(
            registration=lti_platform.registration
        )
        lti_platform.launch(embed)
        assert LtiResourceLink.objects.count() == 2


class TestRoles:
    @pytest.mark.parametrize(
        ("roles", "learner"),
        [
            ([LEARNER], True),
            ([f"{MEMBERSHIP}/Learner#NonCreditLearner"], True),
            (["Learner"], True),
            ([INSTRUCTOR, LEARNER], True),
            ([INSTRUCTOR], False),
            ([f"{MEMBERSHIP}/Instructor#TeachingAssistant"], False),
            # A student of the institution who teaches this course.
            (
                [
                    "http://purl.imsglobal.org/vocab/lis/v2/institution/person#Student",
                    INSTRUCTOR,
                ],
                False,
            ),
            (["http://purl.imsglobal.org/vocab/lis/v2/membership#LearnerX"], False),
            ([], False),
            (None, False),
        ],
    )
    def test_only_a_learner_of_the_course_is_a_learner(
        self, lti_platform, embed, roles, learner
    ):
        lti_platform.launch(embed, roles=roles)
        assert LtiLaunch.objects.get().is_learner is learner


# ─── 3. Session ────────────────────────────────────────────────────


def _session(embed, code, state=None, cookies=None):
    client = APIClient()
    for name, value in (cookies or {}).items():
        client.cookies[name] = value
    return client.post(
        SESSION_URL,
        {"public_id": embed.public_id, "launch": code, "state": state},
        format="json",
    )


@pytest.mark.usefixtures("no_demo_machinery")
class TestSession:
    def test_the_state_from_the_platforms_storage_opens_the_session(
        self, lti_platform, embed
    ):
        response = lti_platform.start(embed)

        assert response.status_code == 201, response.data
        assert response.data["identified"] is True
        assert response.data["problem_slug"] == embed.problem.slug
        claims = token_service.decode(response.data["token"])
        launch = LtiLaunch.objects.get()
        assert claims["scope"] == {
            "problem": embed.problem.slug,
            "mode": "lti",
            "launch": launch.id,
        }
        assert int(claims["sub"]) == launch.account.user_id
        assert launch.code_used_at is not None
        assert "sessionid" not in response.cookies
        assert Session.objects.count() == 0

    def test_the_login_cookie_opens_it_without_a_state(self, lti_platform, embed):
        login, response = lti_platform.launch(embed)
        opened = _session(embed, fragment(response)["lti"], cookies=login.cookie)
        assert opened.status_code == 201

    def test_a_launch_finished_in_another_browser_opens_nothing(
        self, lti_platform, embed
    ):
        """Login CSRF: an attacker makes a whole launch in their own browser,
        cookie included, and hands the victim only its last address."""
        login, attacker = lti_platform.login(), APIClient()
        for name, value in login.cookie.items():
            attacker.cookies[name] = value
        id_token = lti_platform.sign(lti_platform.claims(embed, login.nonce))
        launched = lti_platform.post_launch(login, id_token, client=attacker)
        victim = _session(embed, fragment(launched)["lti"])
        assert victim.status_code == 403
        assert victim.data["code"] == "invalid_launch"

    @pytest.mark.parametrize("renamed", [False, True])
    def test_a_cookie_of_another_login_does_not_count(
        self, lti_platform, embed, renamed
    ):
        login, response = lti_platform.launch(embed)
        cookies = lti_platform.login().cookie
        if renamed:
            cookies = dict(zip(login.cookie, cookies.values(), strict=True))
        refused = _session(embed, fragment(response)["lti"], cookies=cookies)
        assert refused.status_code == 403

    @pytest.mark.parametrize("field", ["public_id", "launch", "state"])
    def test_text_that_cannot_be_encoded_is_refused(self, lti_platform, embed, field):
        """Half of a surrogate pair: JSON can carry one, UTF-8 cannot."""
        login, response = lti_platform.launch(embed)
        body = {
            "public_id": embed.public_id,
            "launch": fragment(response)["lti"],
            "state": login.state,
            field: "\ud800",
        }
        refused = APIClient().post(
            SESSION_URL, json.dumps(body), content_type="application/json"
        )
        assert refused.status_code == (404 if field == "public_id" else 403)

    @pytest.mark.parametrize("state", [None, "", "other login", 5, ["x"]])
    def test_a_browser_that_did_not_start_the_login_gets_nothing(
        self, lti_platform, embed, state
    ):
        """Someone who gets another person's browser to open their launch
        (login CSRF): neither the cookie nor the stored state is there."""
        login, response = lti_platform.launch(embed)
        if state == "other login":
            state = lti_platform.login().state
        code = fragment(response)["lti"]
        refused = _session(embed, code, state)
        assert refused.status_code == 403
        assert refused.data["code"] == "invalid_launch"
        # The code is used up: the right state does not help any more.
        assert _session(embed, code, login.state).status_code == 403

    def test_a_code_works_once(self, lti_platform, embed):
        login, response = lti_platform.launch(embed)
        code = fragment(response)["lti"]
        assert _session(embed, code, login.state).status_code == 201
        assert _session(embed, code, login.state).status_code == 403

    def test_a_code_expires(self, lti_platform, embed):
        login, response = lti_platform.launch(embed)
        LtiLaunch.objects.update(created_at=timezone.now() - timedelta(seconds=121))
        assert (
            _session(embed, fragment(response)["lti"], login.state).status_code == 403
        )

    def test_a_code_is_for_its_own_embed(self, lti_platform, embed):
        login, response = lti_platform.launch(embed)
        other = lti_platform.embed()
        assert (
            _session(other, fragment(response)["lti"], login.state).status_code == 403
        )

    @pytest.mark.parametrize("code", [None, "", "unknown", 5, {"a": 1}])
    def test_no_code_no_session(self, lti_platform, embed, code):
        users_before = User.objects.count()
        response = _session(embed, code)
        assert response.status_code == 403
        assert response.data["code"] == "invalid_launch"
        assert User.objects.count() == users_before

    @pytest.mark.parametrize("what", ["flag", "registration", "embed"])
    def test_switched_off_is_404(self, lti_platform, embed, settings, what):
        login, response = lti_platform.launch(embed)
        if what == "flag":
            settings.LTI_EMBED_ENABLED = False
        else:
            target = lti_platform.registration if what == "registration" else embed
            target.active = False
            target.save()
        assert (
            _session(embed, fragment(response)["lti"], login.state).status_code == 404
        )

    def test_language_seeds_a_new_account_only(self, lti_platform, embed):
        lti_platform.start(embed, language="es")
        profile = LtiAccount.objects.get().user.profile
        assert profile.language_preference == "es"
        lti_platform.start(embed, language="hi")
        profile.refresh_from_db()
        assert profile.language_preference == "es"

    def test_unsupported_language_is_refused(self, lti_platform, embed):
        assert lti_platform.start(embed, language="fr").status_code == 400


# ─── Who the visitor is ────────────────────────────────────────────


class TestIdentity:
    def test_one_account_per_person_per_registration(self, lti_platform, embed):
        ada, _ = lti_platform.visitor(embed)
        again, _ = lti_platform.visitor(lti_platform.embed())
        bob, _ = lti_platform.visitor(embed, sub="sub-bob")
        assert ada == again != bob
        assert LtiAccount.objects.count() == 2

    def test_the_same_sub_on_another_platform_is_another_person(
        self, lti_platform, embed
    ):
        ada, _ = lti_platform.visitor(embed)
        lti_platform.registration = LtiRegistrationFactory()
        lti_platform.deployment = LtiDeploymentFactory(
            registration=lti_platform.registration
        )
        other, _ = lti_platform.visitor(lti_platform.embed())
        assert ada != other

    def test_the_account_cannot_sign_in(self, lti_platform, embed):
        user, _ = lti_platform.visitor(embed)
        assert user.profile.account_kind == AccountKind.LTI
        assert user.profile.firebase_uid.startswith("lti:")
        assert user.email.endswith("@lti.invalid")
        assert not user.has_usable_password()

    def test_no_name_or_email_when_none_is_sent(self, lti_platform, embed):
        lti_platform.visitor(embed)
        account = LtiAccount.objects.get()
        assert (account.sub, account.name, account.email) == ("sub-ada", "", "")

    def test_name_and_email_are_kept_when_sent_and_follow_the_platform(
        self, lti_platform, embed
    ):
        user, _ = lti_platform.visitor(
            embed, name="Ada Lovelace", email="ada@example.edu"
        )
        account = LtiAccount.objects.get()
        assert (account.name, account.email) == ("Ada Lovelace", "ada@example.edu")
        # Not on the Purplex user, where a login could be found by them.
        assert user.email.endswith("@lti.invalid")
        assert (user.first_name, user.last_name) == ("", "")

        lti_platform.visitor(embed, name="Ada King")
        account.refresh_from_db()
        assert (account.name, account.email) == ("Ada King", "ada@example.edu")

        # The administrator turned names off again: what was sent stays.
        lti_platform.visitor(embed)
        account.refresh_from_db()
        assert (account.name, account.email) == ("Ada King", "ada@example.edu")

    def test_never_merged_with_a_purplex_login(self, lti_platform, embed):
        existing = UserProfileFactory(user=UserFactory(email="ada@example.edu")).user
        user, _ = lti_platform.visitor(embed, email="ada@example.edu")
        assert user != existing

    @pytest.mark.parametrize("name", [5, ["Ada"], "x" * 256, "a\x00b"])
    def test_a_name_that_cannot_be_kept_does_not_stop_the_launch(
        self, lti_platform, embed, name
    ):
        lti_platform.visitor(embed, name=name)
        assert LtiAccount.objects.get().name == ""

    def test_name_and_email_are_in_the_persons_data_export(self, lti_platform, embed):
        user, _ = lti_platform.visitor(embed, name="Ada", email="ada@example.edu")
        exported = DataExportService.export_user_data(user)
        assert exported["profile"]["lti_account"] == {
            "platform": lti_platform.registration.name,
            "id": "sub-ada",
            "name": "Ada",
            "email": "ada@example.edu",
            "grades_sent": [],
        }

    def test_deleting_the_person_deletes_what_the_platform_sent(
        self, lti_platform, embed
    ):
        user, _ = lti_platform.visitor(embed, name="Ada", email="ada@example.edu")
        DataDeletionService.request_deletion(user)
        with patch("purplex.users_app.utils.firebase.get_firebase_service") as fb:
            DataDeletionService.execute_hard_deletion(user)
        fb.assert_not_called()
        assert LtiAccount.objects.count() == 0
        assert LtiLaunch.objects.count() == 0


# ─── The visitor's token ───────────────────────────────────────────


class TestToken:
    def test_reaches_its_problem_only(self, lti_platform, embed):
        _, token = lti_platform.visitor(embed)
        client = embed_client(token)
        assert client.get(PROBLEM_URL).data["slug"] == embed.problem.slug
        other = DebugFixProblemFactory()
        assert client.get(f"/api/problems/{other.slug}/hints/").status_code == 403
        assert client.get("/api/user/me/").status_code == 403

    @pytest.mark.parametrize(
        "what", ["flag", "registration", "deployment", "embed", "user"]
    )
    def test_switching_something_off_ends_the_session(
        self, lti_platform, embed, settings, what
    ):
        user, token = lti_platform.visitor(embed)
        if what == "flag":
            settings.LTI_EMBED_ENABLED = False
        elif what == "user":
            User.objects.filter(pk=user.pk).update(is_active=False)
        else:
            target = {
                "registration": lti_platform.registration,
                "deployment": lti_platform.deployment,
                "embed": embed,
            }[what]
            target.active = False
            target.save()
        assert embed_client(token).get(PROBLEM_URL).status_code == 401

    def test_moving_the_embed_to_another_registration_ends_it(
        self, lti_platform, embed
    ):
        _, token = lti_platform.visitor(embed)
        embed.lti_registration = LtiRegistrationFactory()
        embed.save()
        assert embed_client(token).get(PROBLEM_URL).status_code == 401

    def test_the_launch_of_someone_else_is_refused(self, lti_platform, embed):
        user, _ = lti_platform.visitor(embed)
        theirs = LtiLaunchFactory(resource_link=LtiResourceLink.objects.get())
        token = token_service.mint(
            user.id,
            embed.public_id,
            {"problem": embed.problem.slug, "mode": "lti", "launch": theirs.id},
        )
        assert embed_client(token).get(PROBLEM_URL).status_code == 401

    def test_there_is_no_score_token_for_lti(self, lti_platform, embed):
        _, token = lti_platform.visitor(embed)
        response = embed_client(token).post(
            SCORE_URL, {"submission_id": "x"}, format="json"
        )
        assert response.status_code == 403


# ─── Consent ───────────────────────────────────────────────────────


class TestConsent:
    def test_asked_once_and_recorded(self, lti_platform):
        embed = lti_platform.embed(problem=EiplProblemFactory())
        user, token = lti_platform.visitor(embed)
        client = embed_client(token)
        assert client.get(CONSENT_URL).data == {
            "ai_processing": {"required": True, "granted": False},
            "research_use": {"granted": False, "decided": False},
        }
        answer = client.post(
            CONSENT_URL, {"ai_processing": True, "research_use": False}, format="json"
        )
        assert answer.status_code == 201
        assert UserConsent.objects.filter(user=user).count() == 2

        _, later = lti_platform.visitor(embed)
        assert embed_client(later).get(CONSENT_URL).data == {
            "ai_processing": {"required": True, "granted": True},
            "research_use": {"granted": False, "decided": True},
        }

    def test_not_a_boolean_is_400(self, lti_platform, embed):
        _, token = lti_platform.visitor(embed)
        response = embed_client(token).post(
            CONSENT_URL, {"research_use": "yes"}, format="json"
        )
        assert response.status_code == 400


class TestResearchExport:
    def test_included_only_with_research_consent(self, lti_platform, embed):
        exported = {}
        for sub, answer in {"yes": True, "no": False, "unasked": None}.items():
            user, token = lti_platform.visitor(embed, sub=sub)
            if answer is not None:
                embed_client(token).post(
                    CONSENT_URL, {"research_use": answer}, format="json"
                )
            SubmissionFactory(
                user=user, problem=embed.problem, problem_set=embed.problem_set
            )
            exported[sub] = user.id
        users = {s.user_id for s in SubmissionRepository.get_for_research_export()}
        assert {sub for sub, user_id in exported.items() if user_id in users} == {"yes"}


# ─── Submissions ───────────────────────────────────────────────────


def _submit(client, embed, code=FIXED_CODE):
    return client.post(
        SUBMIT_URL,
        {
            "problem_slug": embed.problem.slug,
            "submission_type": "debug_fix",
            "raw_input": code,
        },
        format="json",
    )


def _graded(user, embed, launch, **fields):
    """A graded submission of ``user`` made in ``launch``."""
    submission = SubmissionFactory(
        user=user,
        problem=embed.problem,
        problem_set=embed.problem_set,
        submission_type="debug_fix",
        raw_input=FIXED_CODE,
        execution_status="completed",
        **{"score": 100, "is_correct": True, **fields},
    )
    CodeVariationFactory(submission=submission, generated_code=FIXED_CODE)
    LtiSubmissionFactory(launch=launch, submission=submission)
    return submission


@pytest.mark.usefixtures("no_demo_machinery")
class TestSubmissions:
    def test_a_submission_records_its_launch(self, lti_platform, embed, queued):
        user, token = lti_platform.visitor(embed)
        response = _submit(embed_client(token), embed)
        assert response.status_code == 202, response.data
        submission = Submission.objects.get(user=user)
        assert submission.problem_set == embed.problem_set
        made_in = LtiSubmission.objects.get(submission=submission)
        assert made_in.launch == LtiLaunch.objects.get()
        # The default queue, like any student (no demo queue).
        assert queued.call_args.kwargs.get("queue") is None

    def test_the_last_result_is_shown_again_after_a_relaunch(self, lti_platform, embed):
        user, _ = lti_platform.visitor(embed)
        submission = _graded(user, embed, LtiLaunch.objects.get())
        _, token = lti_platform.visitor(embed)
        shown = embed_client(token).get(LAST_URL)
        assert shown.status_code == 200
        assert shown.data["submission"]["submission_id"] == str(
            submission.submission_id
        )
        assert "score_token" not in shown.data["submission"]

    def test_work_outlasts_a_new_installation_of_the_tool(self, lti_platform, embed):
        """Canvas then sends another deployment ID with the same link ID."""
        user, _ = lti_platform.visitor(embed)
        submission = _graded(user, embed, LtiLaunch.objects.get())
        lti_platform.deployment = LtiDeploymentFactory(
            registration=lti_platform.registration
        )
        same_user, token = lti_platform.visitor(embed)
        assert same_user == user
        shown = embed_client(token).get(LAST_URL).data["submission"]
        assert shown["submission_id"] == str(submission.submission_id)

    def test_work_for_another_link_or_person_is_not_shown(self, lti_platform, embed):
        user, _ = lti_platform.visitor(embed)
        _graded(user, embed, LtiLaunch.objects.get())
        for changes in ({"resource_link": {"id": "link-2"}}, {"sub": "sub-bob"}):
            _, token = lti_platform.visitor(embed, **changes)
            assert embed_client(token).get(LAST_URL).data == {"submission": None}


# ─── What anyone may read ──────────────────────────────────────────


class TestPublicDocuments:
    def test_the_key_set_holds_the_public_key_only(self, lti_platform):
        response = APIClient().get("/embed/lti/jwks/")
        assert response.status_code == 200
        (key,) = response.json()["keys"]
        assert key.keys() == {"kty", "n", "e", "alg", "use", "kid"}
        assert (key["kty"], key["alg"], key["use"]) == ("RSA", "RS256", "sig")

    def test_canvas_configuration(self, lti_platform):
        response = APIClient().get("/embed/lti/config.json")
        assert response.status_code == 200
        config = response.json()
        assert config["oidc_initiation_url"] == f"{TOOL_URL}{LOGIN_URL}"
        # Canvas takes the redirect URI from here when it is given none.
        assert config["target_link_uri"] == f"{TOOL_URL}{LAUNCH_URL}"
        assert config["public_jwk_url"] == f"{TOOL_URL}/embed/lti/jwks/"
        assert config["scopes"] == [SCORE_SCOPE]
        (canvas,) = config["extensions"]
        assert canvas["platform"] == "canvas.instructure.com"
        assert canvas["domain"] == "purplex.example.org"
        assert canvas["privacy_level"] == "anonymous"

    @pytest.mark.parametrize("path", ["/embed/lti/jwks/", "/embed/lti/config.json"])
    def test_flag_off_is_404(self, lti_platform, settings, path):
        settings.LTI_EMBED_ENABLED = False
        assert APIClient().get(path).status_code == 404


# ─── Logs ──────────────────────────────────────────────────────────


def test_no_credential_or_personal_detail_is_logged(lti_platform, embed, logs, queued):
    login = lti_platform.login()
    id_token = lti_platform.sign(
        lti_platform.claims(
            embed, login.nonce, name="Ada Lovelace", email="ada@example.edu"
        )
    )
    launched = lti_platform.post_launch(login, id_token)
    code = fragment(launched)["lti"]
    session = _session(embed, code, login.state)
    _submit(embed_client(session.data["token"]), embed)
    # And the refusals: a replay, a used code, a forged token.
    lti_platform.post_launch(login, id_token)
    _session(embed, code, login.state)
    forged = id_token[:-6] + "AAAAAA"
    lti_platform.post_launch(lti_platform.login(), forged)

    assert "LTI launch verified" in logs.text
    assert "reason=replay" in logs.text
    secrets = {
        "state": login.state,
        "nonce": login.nonce,
        "id_token": id_token,
        "id_token payload": id_token.split(".")[1],
        "code": code,
        "visitor token": session.data["token"],
        "cookie": next(iter(login.cookie.values())),
        "sub": "sub-ada",
        "name": "Ada Lovelace",
        "email": "ada@example.edu",
    }
    logged = {name for name, value in secrets.items() if value in logs.text}
    assert not logged


# ─── Admin ─────────────────────────────────────────────────────────


class TestAdmin:
    @pytest.fixture
    def admin(self, client):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        return client

    def test_the_address_to_paste_is_on_the_embeds_page(
        self, admin, lti_platform, embed
    ):
        page = admin.get(f"/django-admin/embed/embed/{embed.pk}/change/")
        assert f"{TOOL_URL}/embed/{embed.public_id}/" in page.content.decode()

    def test_the_add_form_shows_no_id_or_address(self, admin, lti_platform):
        """The id on an unsaved form is not the one that gets saved."""
        form = admin.get("/django-admin/embed/embed/add/")
        assert form.status_code == 200
        html = form.content.decode()
        assert "field-mode" in html
        assert "field-public_id" not in html
        assert "field-lti_address" not in html

    @pytest.mark.parametrize(
        "model", ["ltiregistration", "ltiaccount", "ltiresourcelink", "ltilaunch"]
    )
    def test_the_lists_open(self, admin, lti_platform, embed, model):
        lti_platform.visitor(embed)
        page = admin.get(f"/django-admin/embed/{model}/")
        assert page.status_code == 200

    def test_a_launch_page_shows_no_hash(self, admin, lti_platform, embed):
        lti_platform.visitor(embed)
        launch = LtiLaunch.objects.get()
        page = admin.get(f"/django-admin/embed/ltilaunch/{launch.pk}/change/")
        assert page.status_code == 200
        html = page.content.decode()
        assert launch.code_hash not in html
        assert launch.state_hash not in html

    def _add_registration(self, admin, **changes):
        return admin.post(
            "/django-admin/embed/ltiregistration/add/",
            {
                "name": "Canvas",
                "issuer": "https://canvas.instructure.com",
                "client_id": "10000000000001",
                "auth_login_url": "https://sso.example.edu/authorize",
                "auth_token_url": "https://sso.example.edu/token",
                "key_set_url": "https://sso.example.edu/jwks",
                "allowed_origins": CANVAS,
                "active": "on",
                "deployments-TOTAL_FORMS": "1",
                "deployments-INITIAL_FORMS": "0",
                "deployments-0-deployment_id": "1:abc",
                "deployments-0-active": "on",
                **changes,
            },
        )

    def test_a_registration_is_added_with_its_deployment(self, admin, lti_platform):
        response = self._add_registration(admin)
        assert response.status_code == 302, response.content
        registration = type(lti_platform.registration).objects.get(
            client_id="10000000000001"
        )
        assert registration.deployments.get().deployment_id == "1:abc"
        assert registration.created_by is not None

    @pytest.mark.parametrize(
        "changes",
        [
            {"key_set_url": "http://sso.example.edu/jwks"},
            {"auth_token_url": "ftp://sso.example.edu/token"},
            {"allowed_origins": "http://canvas.example.edu"},
        ],
    )
    def test_a_platform_must_use_https(self, admin, lti_platform, changes):
        response = self._add_registration(admin, **changes)
        assert response.status_code == 200
        assert b"errorlist" in response.content


def test_the_state_in_the_page_is_not_readable_as_a_visitor_token(lti_platform):
    """Its key is derived for this one use: a state is no token, and back."""
    from purplex.embed.services.token_service import InvalidEmbedToken

    state = lti_platform.login().state
    with pytest.raises(InvalidEmbedToken):
        token_service.decode(state)
    payload = state.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert claims.keys() == {"reg", "nonce", "target", "iat", "exp"}
