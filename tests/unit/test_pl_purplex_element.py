"""The pl-purplex PrairieLearn element's server functions (prepare, render,
parse, grade), run directly with PrairieLearn-shaped ``data``.

The element lives in integrations/prairielearn/example-course/elements/
pl-purplex/. Its score check is the shared reference verifier
(purplex_pl_protocol.py, a verbatim copy of purplex/embed/pl_protocol.py),
so tokens here are signed with Purplex's own module, as Purplex signs them.
"""

import json
import math
import re
import time
from html import unescape

import pytest

from purplex.embed import pl_protocol
from tests.pl_element import ELEMENT_DIR, PROTOCOL_COPY, element_data, load_element

pytestmark = [pytest.mark.unit]

KID = "kidCurrent01"
SECRET = (
    "current-secret-0123456789abcdefghijklmnopqrstuvwxyz"  # pragma: allowlist secret
)
OLD_KID = "kidOld01"
OLD_SECRET = (
    "old-secret-0123456789abcdefghijklmnopqrstuvwxyz0123"  # pragma: allowlist secret
)
ORIGIN = "https://purplex.example.edu"
ELEMENT_HTML = '<pl-purplex embed="pubEmbed01" question="q-sum"></pl-purplex>'
UID = "ada@example.edu"
SEED = 675463183


@pytest.fixture(scope="module")
def element():
    return load_element()


@pytest.fixture
def server_files(tmp_path):
    (tmp_path / "purplex").mkdir()
    _write_config(
        tmp_path,
        {"origin": ORIGIN, "kid": KID, "keys": {KID: SECRET, OLD_KID: OLD_SECRET}},
    )
    return tmp_path


def _write_config(base, config):
    (base / "purplex" / "config.json").write_text(json.dumps(config))


def _launch_of(html: str) -> str:
    match = re.search(r"data-launch='([^']*)'", html)
    assert match, html
    return unescape(match.group(1))


def _score_token(score=100, secret=SECRET, kid=KID, **launch_fields):
    fields = {
        "embed": "pubEmbed01",
        "uid": UID,
        "variant": str(SEED),
        "question": "q-sum",
        **launch_fields,
    }
    launch = pl_protocol.verify_launch(
        pl_protocol.sign_launch(secret, kid, **fields), {kid: secret}
    )
    return pl_protocol.sign_score(secret, launch, score=score, submission="sub-1")


def _graded(element, server_files, token, html=ELEMENT_HTML, **data_options):
    data = element_data(server_files, panel=None, **data_options)
    data["submitted_answers"]["purplex"] = token
    element.parse(html, data)
    assert data["format_errors"] == {}
    element.grade(html, data)
    return data["partial_scores"]["purplex"]


# ─── The protocol copy ─────────────────────────────────────────────


def test_protocol_copy_is_verbatim():
    """The element carries purplex/embed/pl_protocol.py byte for byte."""
    assert PROTOCOL_COPY.read_bytes() == open(pl_protocol.__file__, "rb").read()


def test_protocol_copy_passes_the_shared_vectors(element):
    vectors = json.loads(
        (open(pl_protocol.__file__.replace(".py", "_vectors.json"))).read()
    )
    copy = element.protocol
    keys = {vectors["kid"]: vectors["secret"]}
    launch = vectors["launch"]
    assert (
        copy.verify_launch(launch["token"], keys, now=launch["verify_now"])
        == launch["claims"]
    )
    inputs = dict(launch["input"])
    ttl = inputs.pop("ttl")
    assert (
        copy.sign_launch(vectors["secret"], vectors["kid"], ttl=ttl, **inputs)
        == launch["token"]
    )


def test_element_uses_only_the_standard_library_and_its_copy():
    source = (ELEMENT_DIR / "pl-purplex.py").read_text()
    imports = set(re.findall(r"^(?:from|import) ([a-z_.]+)", source, re.MULTILINE))
    assert {name.split(".")[0] for name in imports} <= {
        "__future__",
        "html",
        "json",
        "math",
        "os",
        "re",
        "typing",
        "urllib",
        "purplex_pl_protocol",
    }


# ─── prepare ───────────────────────────────────────────────────────


class TestAttributes:
    def test_valid_element_prepares(self, element, server_files):
        element.prepare(ELEMENT_HTML, element_data(server_files))

    def test_bytes_element_html_is_accepted(self, element, server_files):
        """PrairieLearn's Python renderer passes the element as bytes."""
        element.prepare(ELEMENT_HTML.encode(), element_data(server_files))

    @pytest.mark.parametrize(
        "html",
        [
            "<pl-purplex></pl-purplex>",
            '<pl-purplex embed=""></pl-purplex>',
            '<pl-purplex embed="bad id"></pl-purplex>',
            '<pl-purplex embed="e" secret="x"></pl-purplex>',
            '<pl-purplex embed="e" weight="-1"></pl-purplex>',
            '<pl-purplex embed="e" height="10"></pl-purplex>',
            '<pl-purplex embed="e" answers-name="a b"></pl-purplex>',
            f'<pl-purplex embed="e" question="{"q" * 256}"></pl-purplex>',
            '<pl-other embed="e"></pl-other>',
            '<pl-purplex embed="e" auto-grade="maybe"></pl-purplex>',
            '<pl-purplex embed="e" auto-grade="2"></pl-purplex>',
            '<pl-purplex embed="e" auto-grade-on="half"></pl-purplex>',
            '<pl-purplex embed="e" auto-grade-on="1.0"></pl-purplex>',
        ],
    )
    def test_author_mistakes_are_errors(self, element, server_files, html):
        with pytest.raises(ValueError):
            element.prepare(html, element_data(server_files))

    @pytest.mark.parametrize(
        ("extra", "auto_grade", "auto_grade_on"),
        [
            ("", True, "any"),
            ('auto-grade=""', True, "any"),
            ('auto-grade="true"', True, "any"),
            ('auto-grade="True"', True, "any"),
            ('auto-grade="false"', False, "any"),
            ('auto-grade="off"', False, "any"),
            ('auto-grade="0"', False, "any"),
            ('auto-grade-on="full"', True, "full"),
            ('auto-grade-on="FULL"', True, "full"),
            ('auto-grade-on="any"', True, "any"),
            ('auto-grade="false" auto-grade-on="full"', False, "full"),
        ],
    )
    def test_auto_grade_attributes(
        self, element, server_files, extra, auto_grade, auto_grade_on
    ):
        html = f'<pl-purplex embed="e" {extra}></pl-purplex>'
        element.prepare(html, element_data(server_files))
        attrs = element.Attributes(html)
        assert (attrs.auto_grade, attrs.auto_grade_on) == (auto_grade, auto_grade_on)


# ─── render ────────────────────────────────────────────────────────


class TestRender:
    def test_question_panel_frames_the_embed_with_a_signed_launch(
        self, element, server_files
    ):
        html = element.render(ELEMENT_HTML, element_data(server_files))

        assert f"src='{ORIGIN}/embed/pubEmbed01/'" in html
        launch = _launch_of(html)
        claims = pl_protocol.verify_launch(launch, {KID: SECRET})
        assert claims["uid"] == UID
        assert claims["variant"] == str(SEED)
        assert (claims["embed"], claims["question"]) == ("pubEmbed01", "q-sum")
        assert claims["kid"] == KID
        assert claims["exp"] - claims["iat"] == pl_protocol.DEFAULT_LAUNCH_TTL_SECONDS
        # The launch is page data, never part of the iframe address.
        src = re.search(r"<iframe[^>]*src='([^']*)'", html).group(1)
        assert launch.split(".")[1] not in src
        assert (
            "<input type='hidden' name='purplex' value='' autocomplete='off'>" in html
        )

    @pytest.mark.parametrize(
        ("extra", "flag"),
        [
            ("", " data-auto-grade='any'>"),
            ('auto-grade-on="full"', " data-auto-grade='full'>"),
            ('auto-grade="false"', None),
            ('auto-grade="false" auto-grade-on="full"', None),
        ],
    )
    def test_question_panel_carries_the_auto_grade_flag(
        self, element, server_files, extra, flag
    ):
        html = element.render(
            f'<pl-purplex embed="pubEmbed01" {extra}></pl-purplex>',
            element_data(server_files),
        )
        root = re.search(r"<div class='pl-purplex'[^>]*>", html).group(0)
        if flag is None:
            assert "data-auto-grade" not in root
        else:
            assert root.endswith(flag)
        # Without the script the page reads as the manual flow.
        assert "press <strong>Save &amp; Grade</strong>" in html

    def test_closed_question_has_no_auto_grade_flag(self, element, server_files):
        html = element.render(ELEMENT_HTML, element_data(server_files, editable=False))
        assert "data-auto-grade" not in html

    def test_secret_never_reaches_the_page(self, element, server_files):
        html = element.render(ELEMENT_HTML, element_data(server_files))
        assert SECRET not in html and OLD_SECRET not in html

    def test_every_render_has_a_fresh_nonce(self, element, server_files):
        first = element.render(ELEMENT_HTML, element_data(server_files))
        second = element.render(ELEMENT_HTML, element_data(server_files))
        nonces = {
            pl_protocol.verify_launch(_launch_of(h), {KID: SECRET})["nonce"]
            for h in (first, second)
        }
        assert len(nonces) == 2

    def test_no_user_data_shows_an_error_and_no_launch(self, element, server_files):
        html = element.render(ELEMENT_HTML, element_data(server_files, uid=None))
        assert "does not give it the student" in html
        assert "data-launch" not in html and "<iframe" not in html

    @pytest.mark.parametrize(
        "config",
        [
            None,
            "not json",
            {"origin": ORIGIN, "kid": KID, "keys": {KID: "short"}},
            {"origin": ORIGIN, "kid": "other", "keys": {KID: SECRET}},
            {"origin": "javascript:alert(1)", "kid": KID, "keys": {KID: SECRET}},
            {"origin": ORIGIN + "/path", "kid": KID, "keys": {KID: SECRET}},
            {"origin": ORIGIN, "kid": KID, "keys": {}},
        ],
    )
    def test_missing_or_bad_config_shows_an_error(self, element, server_files, config):
        path = server_files / "purplex" / "config.json"
        if config is None:
            path.unlink()
        elif isinstance(config, str):
            path.write_text(config)
        else:
            _write_config(server_files, config)
        html = element.render(ELEMENT_HTML, element_data(server_files))
        assert "Purplex is not set up for this course" in html
        assert "data-launch" not in html

    def test_closed_question_signs_no_launch(self, element, server_files):
        html = element.render(ELEMENT_HTML, element_data(server_files, editable=False))
        assert "This question is closed" in html
        assert "data-launch" not in html

    def test_previous_token_is_kept_but_junk_is_not(self, element, server_files):
        data = element_data(server_files)
        token = _score_token()
        data["raw_submitted_answers"]["purplex"] = token
        assert f"value='{token}'" in element.render(ELEMENT_HTML, data)
        data["raw_submitted_answers"]["purplex"] = "' onfocus='alert(1)"
        assert "value=''" in element.render(ELEMENT_HTML, data)

    def test_recorded_percent_is_the_score_grade_accepted(self, element, server_files):
        def recorded(token, partial):
            data = element_data(server_files)
            data["raw_submitted_answers"]["purplex"] = token
            data["partial_scores"]["purplex"] = partial
            html = element.render(ELEMENT_HTML, data)
            match = re.search(r"data-recorded-percent='(\d+)'", html)
            return match and match.group(1)

        token = _score_token(score=57)
        assert recorded(token, _graded(element, server_files, token)) == "57"
        # Not graded, refused, or no result: never said to be saved.
        assert recorded(token, {}) is None
        forged = _score_token(score=57, secret=OLD_SECRET)
        assert recorded(forged, _graded(element, server_files, forged)) is None
        assert recorded("", {"feedback": "Purplex score: 57%."}) is None

    def test_answer_panel_is_empty(self, element, server_files):
        assert (
            element.render(ELEMENT_HTML, element_data(server_files, panel="answer"))
            == ""
        )

    def test_submission_panel_shows_feedback_escaped(self, element, server_files):
        data = element_data(server_files, panel="submission")
        data["partial_scores"]["purplex"] = {"score": 0, "feedback": "<b>no</b>"}
        html = element.render(ELEMENT_HTML, data)
        assert "&lt;b&gt;no&lt;/b&gt;" in html and "<b>" not in html


# ─── parse and grade ───────────────────────────────────────────────


class TestGrade:
    def test_missing_token_is_a_format_error(self, element, server_files):
        for value in (None, "", "   "):
            data = element_data(server_files, panel=None)
            if value is not None:
                data["submitted_answers"]["purplex"] = value
            element.parse(ELEMENT_HTML, data)
            assert data["format_errors"]["purplex"].startswith("No Purplex result yet")

    @pytest.mark.parametrize("score", [0, 37, 100])
    def test_genuine_token_sets_the_score(self, element, server_files, score):
        partial = _graded(element, server_files, _score_token(score=score))
        assert partial["score"] == score / 100
        assert partial["weight"] == 1
        assert partial["feedback"] == f"Purplex score: {score}%."

    def test_prairielearn_badge_shows_every_reported_percent(self, element):
        # PrairieLearn shows floor(score * 100); 0.57 * 100 is 56.99…
        for percent in range(101):
            score = element._score_of(percent)
            assert math.floor(score * 100) == percent
            assert score == pytest.approx(percent / 100)

    def test_token_from_a_key_being_rotated_out_still_counts(
        self, element, server_files
    ):
        token = _score_token(secret=OLD_SECRET, kid=OLD_KID)
        assert _graded(element, server_files, token)["score"] == 1

    @pytest.mark.parametrize(
        "field, value",
        [
            ("uid", "bob@example.edu"),
            ("variant", "1"),
            ("question", "q-other"),
            ("embed", "otherEmbed"),
        ],
    )
    def test_token_for_someone_or_something_else_gets_no_credit(
        self, element, server_files, field, value
    ):
        partial = _graded(element, server_files, _score_token(**{field: value}))
        assert partial["score"] == 0
        assert "another student, in another variant" in partial["feedback"]

    @pytest.mark.parametrize(
        "field, value",
        [("course_instance", "CS101-Spring"), ("assessment", "exam1")],
    )
    def test_token_for_another_assessment_gets_no_credit(
        self, element, server_files, field, value
    ):
        """The element's course-instance and assessment labels are checked,
        not only signed: a homework token earns nothing on the exam."""
        html = (
            '<pl-purplex embed="pubEmbed01" question="q-sum" '
            'course-instance="CS101-Fall" assessment="hw1"></pl-purplex>'
        )
        labels = {"course_instance": "CS101-Fall", "assessment": "hw1"}
        assert (
            _graded(element, server_files, _score_token(**labels), html)["score"] == 1
        )
        token = _score_token(**{**labels, field: value})
        partial = _graded(element, server_files, token, html)
        assert partial["score"] == 0

    def test_token_replayed_on_another_variant_gets_no_credit(
        self, element, server_files
    ):
        token = _score_token()
        partial = _graded(element, server_files, token, variant_seed=SEED + 1)
        assert partial["score"] == 0
        assert "another student, in another variant" in partial["feedback"]

    def test_token_replayed_by_another_student_gets_no_credit(
        self, element, server_files
    ):
        partial = _graded(element, server_files, _score_token(), uid="bob@example.edu")
        assert partial["score"] == 0

    def test_forged_tokens_get_no_credit(self, element, server_files):
        genuine = _score_token(score=10)
        prefix, body, mac = genuine.split(".")
        claims = json.loads(pl_protocol._b64decode(body))
        claims["score"] = 100
        tampered = ".".join(
            [
                prefix,
                pl_protocol._b64encode(
                    json.dumps(claims, sort_keys=True, separators=(",", ":")).encode()
                ),
                mac,
            ]
        )
        guessed = _score_token(secret="a-guessed-secret-0123456789abcdefghijk")
        launch_as_score = pl_protocol.sign_launch(
            SECRET, KID, embed="pubEmbed01", uid=UID, variant=str(SEED)
        )
        for token in (tampered, guessed, launch_as_score, "pxs1.e30.AAAA", "junk"):
            partial = _graded(element, server_files, token)
            assert partial["score"] == 0, token
            assert partial["feedback"].startswith("This is not a genuine Purplex")

    def test_stale_token_gets_no_credit(self, element, server_files, monkeypatch):
        token = _score_token()
        later = time.time() + pl_protocol.DEFAULT_SCORE_MAX_AGE_SECONDS + 120
        monkeypatch.setattr(element.protocol.time, "time", lambda: later)
        partial = _graded(element, server_files, token)
        assert partial["score"] == 0
        assert "too old" in partial["feedback"]

    def test_without_user_data_nothing_counts(self, element, server_files):
        partial = _graded(element, server_files, _score_token(), uid=None)
        assert partial["score"] == 0

    def test_without_config_nothing_counts(self, element, server_files):
        (server_files / "purplex" / "config.json").unlink()
        partial = _graded(element, server_files, _score_token())
        assert partial["score"] == 0
        assert "not set up" in partial["feedback"]

    def test_grade_ignores_identity_claims_in_the_answers(self, element, server_files):
        """grade() takes uid and variant from PrairieLearn, not from what the
        browser submitted alongside the token."""
        data = element_data(server_files, panel=None, uid="bob@example.edu")
        data["submitted_answers"]["purplex"] = _score_token()
        data["submitted_answers"]["uid"] = UID
        data["raw_submitted_answers"]["uid"] = UID
        element.grade(ELEMENT_HTML, data)
        assert data["partial_scores"]["purplex"]["score"] == 0

    def test_weight_attribute_is_used(self, element, server_files):
        html = (
            '<pl-purplex embed="pubEmbed01" question="q-sum" weight="3"></pl-purplex>'
        )
        data = element_data(server_files, panel=None)
        data["submitted_answers"]["purplex"] = _score_token()
        element.grade(html, data)
        assert data["partial_scores"]["purplex"]["weight"] == 3
