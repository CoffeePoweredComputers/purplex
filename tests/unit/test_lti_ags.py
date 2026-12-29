"""What Purplex says to an LTI platform's gradebook, and how it reads the
answers (Assignment and Grade Services)."""

import json
from datetime import UTC, datetime, timedelta, timezone
from itertools import count

import jwt
import pytest
from django.core.exceptions import ImproperlyConfigured

from purplex.embed.services import lti_ags, lti_http, lti_keys
from purplex.embed.services.lti_http import PlatformResponse, PlatformUnavailable
from tests.factories import LtiRegistrationFactory
from tests.lti_platform import SCORE_SCOPE, TOOL_PEM, answer

pytestmark = pytest.mark.unit

LINEITEM = "https://canvas.example.edu/api/lti/courses/1/line_items/2"
WHEN = datetime(2026, 12, 28, 9, 30, 15, 123456, tzinfo=UTC)
CANVAS_SUBMISSION = "https://canvas.instructure.com/lti/submission"
SCORE = lti_ags.Score(user_id="sub-ada", given=50, timestamp=WHEN)

_ids = count(1)


@pytest.fixture
def registration(settings):
    settings.LTI_TOOL_PRIVATE_KEY = TOOL_PEM
    # Tokens are kept in the cache by registration.
    return LtiRegistrationFactory.build(id=next(_ids))


class Platform:
    """Answers in order; the last answer repeats."""

    def __init__(self):
        self.token_answers = []
        self.score_answers = [answer(204)]
        self.tokens = 0
        self.sent = []

    def __call__(self, method, url, *, headers, data):
        assert method == "POST"
        if not url.endswith("/scores"):
            self.tokens += 1
            if self.token_answers:
                return self.token_answers.pop(0)
            return answer(200, {"access_token": f"t{self.tokens}", "expires_in": 3600})
        self.sent.append((url, headers, json.loads(data)))
        answers = self.score_answers
        return answers.pop(0) if len(answers) > 1 else answers[0]


@pytest.fixture
def platform(monkeypatch):
    fake = Platform()
    monkeypatch.setattr(lti_http, "transport", fake)
    return fake


class TestClientAssertion:
    def test_the_published_key_checks_it(self, registration):
        signed = lti_ags.client_assertion(registration)
        (published,) = lti_keys.jwks()["keys"]
        assert jwt.get_unverified_header(signed)["kid"] == published["kid"]
        claims = jwt.decode(
            signed,
            jwt.PyJWK.from_dict(published),
            algorithms=["RS256"],
            audience=registration.auth_token_url,
            issuer=registration.client_id,
        )
        assert claims["sub"] == registration.client_id
        assert claims["exp"] - claims["iat"] == 300

    def test_each_has_its_own_id(self, registration):
        ids = {
            jwt.decode(
                lti_ags.client_assertion(registration),
                options={"verify_signature": False},
            )["jti"]
            for _ in range(3)
        }
        assert len(ids) == 3

    def test_without_a_key_nothing_is_sent(self, registration, settings, platform):
        settings.LTI_TOOL_PRIVATE_KEY = ""
        with pytest.raises(ImproperlyConfigured):
            lti_ags.post_score(registration, LINEITEM, SCORE)
        assert platform.tokens == 0


class TestScoreBody:
    PLAIN = {
        "userId": "sub-ada",
        "scoreGiven": 50,
        "scoreMaximum": 100,
        "activityProgress": "Completed",
        "gradingProgress": "FullyGraded",
        "timestamp": "2026-12-28T09:30:15.123Z",
    }

    def test_only_what_the_standard_asks_for(self):
        for family in ("", "moodle"):
            for first in (None, WHEN):
                score = lti_ags.Score(
                    user_id="sub-ada",
                    given=50,
                    timestamp=WHEN,
                    first_submitted_at=first,
                    platform_family=family,
                )
                assert lti_ags.score_body(score) == self.PLAIN

    def test_the_first_score_in_canvas_is_dated_when_the_work_was_done(self):
        submitted = datetime(
            2026, 12, 28, 10, 0, tzinfo=timezone(timedelta(hours=1), "CET")
        )
        score = lti_ags.Score(
            user_id="sub-ada",
            given=50,
            timestamp=WHEN,
            first_submitted_at=submitted,
            platform_family="canvas",
        )
        assert lti_ags.score_body(score) == {
            **self.PLAIN,
            "submission": {"submittedAt": "2026-12-28T09:00:00.000Z"},
        }

    def test_a_later_score_in_canvas_is_no_new_attempt(self):
        score = lti_ags.Score(
            user_id="sub-ada", given=50, timestamp=WHEN, platform_family="canvas"
        )
        assert lti_ags.score_body(score) == {
            **self.PLAIN,
            CANVAS_SUBMISSION: {"new_submission": False},
        }


@pytest.mark.parametrize(
    ("lineitem", "scores"),
    [
        (LINEITEM, f"{LINEITEM}/scores"),
        (f"{LINEITEM}/", f"{LINEITEM}/scores"),
        (
            "https://moodle.example/mod/lti/services.php/2/lineitems/5/lineitem?type_id=1",
            "https://moodle.example/mod/lti/services.php/2/lineitems/5/lineitem/scores"
            "?type_id=1",
        ),
    ],
)
def test_the_address_scores_go_to(lineitem, scores):
    assert lti_ags.scores_url(lineitem) == scores


class TestAccessToken:
    def test_one_token_serves_many_scores(self, registration, platform):
        for _ in range(3):
            lti_ags.post_score(registration, LINEITEM, SCORE)
        assert platform.tokens == 1
        assert {headers["Authorization"] for _, headers, _ in platform.sent} == {
            "Bearer t1"
        }

    def test_the_client_the_address_or_the_key_changing_needs_another(
        self, registration, platform, settings
    ):
        lti_ags.post_score(registration, LINEITEM, SCORE)
        registration.client_id = f"{registration.client_id}0"
        lti_ags.post_score(registration, LINEITEM, SCORE)
        registration.auth_token_url = "https://sso.example.edu/another"
        lti_ags.post_score(registration, LINEITEM, SCORE)
        settings.LTI_TOOL_PRIVATE_KEY = lti_keys.generate_private_key()
        lti_ags.post_score(registration, LINEITEM, SCORE)
        assert platform.tokens == 4

    @pytest.mark.parametrize("lifetime", [60, 0, None, "soon"])
    def test_a_token_that_does_not_last_is_not_kept(
        self, registration, platform, lifetime
    ):
        short = answer(200, {"access_token": "short", "expires_in": lifetime})
        platform.token_answers = [short, short]
        lti_ags.post_score(registration, LINEITEM, SCORE)
        lti_ags.post_score(registration, LINEITEM, SCORE)
        assert platform.tokens == 2

    def test_what_was_granted(self, registration, platform):
        platform.token_answers = [
            answer(
                200,
                {
                    "access_token": "t",
                    "expires_in": 60,
                    "scope": f"openid {SCORE_SCOPE}",
                },
            )
        ]
        token = lti_ags.request_access_token(registration)
        assert (token.value, token.expires_in) == ("t", 60)
        assert token.scopes == ["openid", SCORE_SCOPE]

    def test_it_does_not_show_when_printed(self):
        token = lti_ags.AccessToken(value="very-secret", expires_in=1, scopes=[])
        assert "very-secret" not in repr(token)

    def test_a_refusal_says_why(self, registration, platform):
        platform.token_answers = [
            answer(400, {"error": "invalid_client", "error_description": "no such key"})
        ]
        with pytest.raises(lti_ags.TokenRefused, match="400 no such key"):
            lti_ags.post_score(registration, LINEITEM, SCORE)
        assert platform.sent == []

    @pytest.mark.parametrize("body", [{}, [], "text", {"access_token": 5}, "null"])
    def test_an_answer_without_a_token_is_no_answer(self, registration, platform, body):
        platform.token_answers = [answer(200, body)]
        with pytest.raises(PlatformUnavailable):
            lti_ags.post_score(registration, LINEITEM, SCORE)


class TestPostScore:
    def test_the_request(self, registration, platform):
        lti_ags.post_score(registration, LINEITEM, SCORE)
        [(url, headers, body)] = platform.sent
        assert url == f"{LINEITEM}/scores"
        assert headers == {
            "Authorization": "Bearer t1",
            "Content-Type": "application/vnd.ims.lis.v1.score+json",
        }
        assert body == lti_ags.score_body(SCORE)

    def test_a_kept_token_that_no_longer_works_is_replaced_once(
        self, registration, platform
    ):
        platform.score_answers = [answer(401), answer(200)]
        lti_ags.post_score(registration, LINEITEM, SCORE)
        assert [headers["Authorization"] for _, headers, _ in platform.sent] == [
            "Bearer t1",
            "Bearer t2",
        ]
        # The new one is kept in its place.
        lti_ags.post_score(registration, LINEITEM, SCORE)
        assert platform.tokens == 2

    def test_a_second_401_is_a_refusal(self, registration, platform):
        platform.score_answers = [answer(401, {"errors": {"message": "key is off"}})]
        with pytest.raises(lti_ags.ScoreRefused, match="401 key is off") as refused:
            lti_ags.post_score(registration, LINEITEM, SCORE)
        assert refused.value.status == 401
        assert len(platform.sent) == 2

    @pytest.mark.parametrize(
        ("status", "body", "throttled"),
        [
            (429, "", True),
            # What Canvas answers by default.
            (403, "403 Forbidden (Rate Limit Exceeded)\n", True),
            (403, "Forbidden", False),
            (400, "rate limit", False),
        ],
    )
    def test_asked_to_slow_down(self, registration, platform, status, body, throttled):
        platform.score_answers = [answer(status, body)]
        with pytest.raises(lti_ags.ScoreRefused) as refused:
            lti_ags.post_score(registration, LINEITEM, SCORE)
        assert refused.value.is_throttled is throttled

    @pytest.mark.parametrize(
        ("status", "message", "unpublished"),
        [
            (422, "This assignment is still unpublished", True),
            (422, "This course has concluded", False),
            (403, "This assignment is still unpublished", False),
        ],
    )
    def test_not_published(self, registration, platform, status, message, unpublished):
        platform.score_answers = [answer(status, {"errors": {"message": message}})]
        with pytest.raises(lti_ags.ScoreRefused) as refused:
            lti_ags.post_score(registration, LINEITEM, SCORE)
        assert refused.value.is_unpublished is unpublished


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        # Canvas.
        (
            {"errors": {"type": "unprocessable_entity", "message": "Unpublished"}},
            "Unpublished",
        ),
        ({"errors": [{"message": "Not found"}]}, "Not found"),
        # OAuth.
        ({"error": "invalid_scope", "error_description": "Not yours"}, "Not yours"),
        ({"error": "invalid_scope"}, "invalid_scope"),
        ("Two\n  lines\x00", "Two lines"),
        ({"error": "Half an emoji: \ud83d"}, "Half an emoji: ?"),
        ({"error": "A whole one: \U0001f600"}, "A whole one: \U0001f600"),
        ("x" * 1000, "x" * 200),
        ("<html><body>Oops</body></html>", ""),
        ({"something": "else"}, ""),
        ([], ""),
        ("null", ""),
        ("", ""),
    ],
)
def test_the_reason_in_a_refusal(body, reason):
    assert lti_ags.PlatformRefused("Refused", answer(418, body)).reason == reason


def test_a_refusal_that_is_not_text_has_a_reason_that_can_be_stored():
    refusal = lti_ags.PlatformRefused("Refused", PlatformResponse(500, b"\xff\x00\xfe"))
    assert "\x00" not in str(refusal)
