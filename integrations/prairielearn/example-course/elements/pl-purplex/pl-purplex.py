"""pl-purplex: one Purplex problem inside a PrairieLearn question, for credit.

Usage in a question's ``question.html``::

    <pl-purplex embed="PUBLIC_ID" question="purplex-debug-fix"></pl-purplex>

Attributes:
    embed: Purplex embed public id (required; from Purplex's Django admin).
    question: A label for this question, signed into the launch and checked
        again in ``grade()`` (default ""). Give every question that uses
        the same embed a different label.
    course-instance, assessment: Labels signed into the launch and checked
        again in ``grade()`` (default "").
    answers-name: Name of the submitted answer (default "purplex").
    weight: Weight of this element's score (default 1).
    height: Frame height in px to start with (default 600). The frame grows
        when the problem needs more.
    auto-grade: Save and grade the question as soon as Purplex reports the
        student's score, with PrairieLearn's Save and Save & Grade buttons
        hidden (default true; "false" for the manual Save & Grade flow).
        Every auto-grade is a graded submission: on an assessment with
        limited attempts it spends one as soon as Purplex reports a score.
    auto-grade-on: "any" (default): auto-grade any reported score; "full":
        auto-grade only a full score (1.0); a lower score shows the buttons
        again so the student can record it with Save & Grade.

The shared secret and the Purplex address come from
``serverFilesCourse/purplex/config.json`` (see ``config.example.json``),
which PrairieLearn never sends to a browser::

    {"origin": "https://purplex.example.edu",
     "kid": "<current key id>",
     "keys": {"<key id>": "<secret>", ...}}

New launches are signed with ``kid``; score tokens are accepted from any key
in ``keys`` (so an old key keeps working while it is being rotated out).

What happens:

- ``render()`` (question panel): signs a single-use launch for the variant's
  owner (``data["options"]["user"]["uid"]``) and this variant
  (``data["variant_seed"]``), and renders the iframe
  ``<origin>/embed/<embed>/`` with the launch in a ``data-`` attribute,
  never in the iframe's address. ``pl-purplex.js`` hands it to the iframe by
  ``postMessage`` and writes the ``score_token`` of
  ``SPLICE.reportScoreAndState`` into the hidden input.
- With ``auto-grade`` on, ``pl-purplex.js`` then presses PrairieLearn's own
  Save & Grade button for the student (see the script for when it does not).
  Nothing about trust changes: ``grade()`` below still decides the score.
- ``parse()``: a missing token is a format error (no grade, no attempt).
- ``grade()``: verifies the token with the shared secret against the uid,
  variant, embed and question PrairieLearn itself knows (never values from
  the browser) and sets the score to the token's score. A forged, tampered,
  replayed (other student, variant or question) or stale token scores 0 with
  a message saying why.

Only the Python standard library and the protocol module next to this file
(``purplex_pl_protocol.py``, a verbatim copy of Purplex's
``purplex/embed/pl_protocol.py``) are used.
"""

from __future__ import annotations

import html
import json
import math
import os
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote

import purplex_pl_protocol as protocol

ELEMENT = "pl-purplex"
CONFIG_PATH = ("purplex", "config.json")
DEFAULT_ANSWERS_NAME = "purplex"
DEFAULT_HEIGHT = 600
MIN_HEIGHT, MAX_HEIGHT = 320, 2000
MIN_SECRET_CHARS = 32

_ATTRIBUTES = {
    "embed",
    "question",
    "course-instance",
    "assessment",
    "answers-name",
    "weight",
    "height",
    "auto-grade",
    "auto-grade-on",
}
AUTO_GRADE_ON = ("any", "full")
_TRUE = {"true", "t", "1", "yes", "y", "on"}
_FALSE = {"false", "f", "0", "no", "n", "off"}
_ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?$")
_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SCORE_TOKEN_RE = re.compile(r"^pxs1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")

# The feedback of a genuine result; _recorded_percent reads it back.
SCORE_FEEDBACK = "Purplex score: {percent}%."
_SCORE_FEEDBACK_RE = re.compile(r"Purplex score: ([0-9]{1,3})%\.")

MISSING_TOKEN = (
    "No Purplex result yet. Finish the problem in the Purplex frame, wait "
    "until it shows your result, then press Save & Grade."
)
NO_USER = (
    "This question cannot show its Purplex problem: PrairieLearn does not "
    "give it the student's identity. Please tell your instructor."
)
NO_USER_STAFF = (
    "Course staff: turn on “Allow questions to access user identity” "
    "in the course settings (questionsReceiveUserData in infoCourse.json in "
    "development). Questions shared from another course and group "
    "assessments cannot use pl-purplex."
)
NOT_CONFIGURED = (
    "This question cannot show its Purplex problem: Purplex is not set up "
    "for this course. Please tell your instructor."
)
CLOSED = "This question is closed: the Purplex problem is not shown."
REASONS = {
    "mismatch": (
        "This Purplex result was earned by another student, in another "
        "variant or for another question, so it gives no credit. Finish the "
        "problem in the frame on this page and press Save & Grade again."
    ),
    "expired": (
        "This Purplex result is too old to count. Finish the problem again "
        "and press Save & Grade."
    ),
}
NOT_GENUINE = (
    "This is not a genuine Purplex result, so it gives no credit. Finish "
    "the problem in the Purplex frame and press Save & Grade."
)


class ConfigError(Exception):
    """serverFilesCourse/purplex/config.json is missing or malformed."""


class _FirstTag(HTMLParser):
    """Attributes of the first start tag (the element itself)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tag: str | None = None
        self.attrs: dict[str, str | None] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        if self.tag is None:
            self.tag = tag
            self.attrs = dict(attrs)


class Attributes:
    """The element's attributes, checked."""

    def __init__(self, element_html: str | bytes) -> None:
        if isinstance(element_html, bytes):
            # PrairieLearn's Python question renderer passes the element as
            # serialized bytes (seen with the 2026-12-19 image).
            element_html = element_html.decode("utf-8")
        parser = _FirstTag()
        parser.feed(element_html)
        parser.close()
        if parser.tag != ELEMENT:
            raise ValueError(f"{ELEMENT}: not a {ELEMENT} element")
        raw = parser.attrs
        unknown = sorted(set(raw) - _ATTRIBUTES)
        if unknown:
            raise ValueError(f"{ELEMENT}: unknown attribute(s) {', '.join(unknown)}")
        self.embed = (raw.get("embed") or "").strip()
        if not self.embed or not _NAME_RE.match(self.embed):
            raise ValueError(
                f'{ELEMENT}: embed="<Purplex embed public id>" is required'
            )
        self.question = raw.get("question") or ""
        self.course_instance = raw.get("course-instance") or ""
        self.assessment = raw.get("assessment") or ""
        for label in (self.question, self.course_instance, self.assessment):
            if len(label) > protocol.MAX_FIELD_CHARS:
                raise ValueError(f"{ELEMENT}: labels are at most 255 characters")
        self.answers_name = raw.get("answers-name") or DEFAULT_ANSWERS_NAME
        if not _NAME_RE.match(self.answers_name):
            raise ValueError(f"{ELEMENT}: answers-name must be letters, digits, - or _")
        self.weight = _int_attribute(raw, "weight", 1, 0, 1000)
        self.height = _int_attribute(
            raw, "height", DEFAULT_HEIGHT, MIN_HEIGHT, MAX_HEIGHT
        )
        self.auto_grade = _bool_attribute(raw, "auto-grade", True)
        self.auto_grade_on = (raw.get("auto-grade-on") or "any").strip().lower()
        if self.auto_grade_on not in AUTO_GRADE_ON:
            raise ValueError(f'{ELEMENT}: auto-grade-on must be "any" or "full"')


def _bool_attribute(raw: dict[str, str | None], name: str, default: bool) -> bool:
    # The spellings PrairieLearn's own boolean attributes accept.
    value = raw.get(name)
    if value is None or value.strip() == "":
        return default
    if value.strip().lower() in _TRUE:
        return True
    if value.strip().lower() in _FALSE:
        return False
    raise ValueError(f'{ELEMENT}: {name} must be "true" or "false"')


def _int_attribute(
    raw: dict[str, str | None], name: str, default: int, low: int, high: int
) -> int:
    value = raw.get(name)
    if value is None or value == "":
        return default
    try:
        number = int(value)
    except ValueError:
        raise ValueError(f"{ELEMENT}: {name} must be a whole number") from None
    if not low <= number <= high:
        raise ValueError(f"{ELEMENT}: {name} must be between {low} and {high}")
    return number


def load_config(data: dict[str, Any]) -> dict[str, Any]:
    """The course's Purplex settings from serverFilesCourse, checked."""
    base = data.get("options", {}).get("server_files_course_path")
    if not base:
        raise ConfigError("no serverFilesCourse path")
    try:
        with open(os.path.join(base, *CONFIG_PATH), encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, ValueError) as error:
        raise ConfigError("cannot read purplex/config.json") from error
    if not isinstance(config, dict):
        raise ConfigError("config is not an object")
    origin, kid, keys = config.get("origin"), config.get("kid"), config.get("keys")
    if not isinstance(origin, str) or not _ORIGIN_RE.match(origin):
        raise ConfigError("origin must be scheme://host[:port]")
    if not isinstance(keys, dict) or not keys:
        raise ConfigError("keys must be a non-empty object")
    for key_id, secret in keys.items():
        if not _NAME_RE.match(key_id) or not isinstance(secret, str):
            raise ConfigError("keys must map key ids to secrets")
        if len(secret) < MIN_SECRET_CHARS:
            raise ConfigError("secret too short")
    if not isinstance(kid, str) or kid not in keys:
        raise ConfigError("kid must name one of keys")
    return {"origin": origin, "kid": kid, "keys": dict(keys)}


def _user_uid(data: dict[str, Any]) -> str | None:
    user = data.get("options", {}).get("user")
    if not isinstance(user, dict):
        return None
    uid = user.get("uid")
    return uid if isinstance(uid, str) and uid else None


def _alert(kind: str, *paragraphs: str) -> str:
    body = "".join(f"<p class='mb-1'>{html.escape(p)}</p>" for p in paragraphs)
    return f"<div class='alert alert-{kind} pl-purplex-alert' role='alert'>{body}</div>"


# ─── PrairieLearn element functions ──────────────────────────────────────


def prepare(element_html: str, data: dict[str, Any]) -> None:
    """Check the attributes when the variant is made (errors reach the author)."""
    Attributes(element_html)


def render(element_html: str, data: dict[str, Any]) -> str:
    attrs = Attributes(element_html)
    panel = data.get("panel")
    if panel == "question":
        return _question_panel(attrs, data)
    if panel == "submission":
        return _submission_panel(attrs, data)
    return ""


def _question_panel(attrs: Attributes, data: dict[str, Any]) -> str:
    uid = _user_uid(data)
    if uid is None:
        return _alert("danger", NO_USER, NO_USER_STAFF)
    try:
        config = load_config(data)
    except ConfigError:
        return _alert("danger", NOT_CONFIGURED)
    if not data.get("editable"):
        # No launch: a closed question, or staff looking at a student's
        # variant, must not open a Purplex session as that student.
        return _alert("info", CLOSED)

    launch = protocol.sign_launch(
        config["keys"][config["kid"]],
        config["kid"],
        embed=attrs.embed,
        uid=uid,
        variant=str(data["variant_seed"]),
        question=attrs.question,
        course_instance=attrs.course_instance,
        assessment=attrs.assessment,
    )
    # Keep the last submitted token so pressing Save & Grade again without
    # new work does not replace a score with "no result".
    previous = (data.get("raw_submitted_answers") or {}).get(attrs.answers_name)
    if not isinstance(previous, str) or not _SCORE_TOKEN_RE.match(previous):
        previous = ""
    src = f"{config['origin']}/embed/{quote(attrs.embed, safe='')}/"
    # The script decides whether it can auto-grade on this page; until then
    # (and without the script) the page reads as the manual flow.
    auto = (
        f" data-auto-grade='{html.escape(attrs.auto_grade_on)}'"
        if attrs.auto_grade
        else ""
    )
    recorded = _recorded_percent(attrs, data) if previous else None
    if recorded is not None:
        auto += f" data-recorded-percent='{recorded}'"
    return (
        f"<div class='pl-purplex' data-origin='{html.escape(config['origin'])}'"
        f" data-launch='{html.escape(launch)}'{auto}>"
        f"<iframe class='pl-purplex-frame d-block w-100 border rounded' src='{html.escape(src)}'"
        f" title='Purplex problem' referrerpolicy='origin'"
        f" style='height: {attrs.height}px'></iframe>"
        f"<input type='hidden' name='{html.escape(attrs.answers_name)}'"
        # A reload must not put an unsaved token back (Firefox restores fields).
        f" value='{html.escape(previous)}' autocomplete='off'>"
        "<p class='pl-purplex-status mt-2 mb-0' role='status' aria-live='polite'>"
        "Work on the problem in the frame. When Purplex shows your result, "
        "press <strong>Save &amp; Grade</strong> to record it here.</p>"
        "</div>"
    )


def _recorded_percent(attrs: Attributes, data: dict[str, Any]) -> int | None:
    """The score grade() accepted for the submission shown, if it did."""
    partial = (data.get("partial_scores") or {}).get(attrs.answers_name) or {}
    match = _SCORE_FEEDBACK_RE.fullmatch(str(partial.get("feedback") or ""))
    return int(match.group(1)) if match else None


def _submission_panel(attrs: Attributes, data: dict[str, Any]) -> str:
    name = attrs.answers_name
    format_error = (data.get("format_errors") or {}).get(name)
    if format_error:
        return _alert("warning", str(format_error))
    partial = (data.get("partial_scores") or {}).get(name) or {}
    feedback = partial.get("feedback")
    if not feedback:
        return ""
    kind = "success" if partial.get("score", 0) > 0 else "warning"
    return _alert(kind, str(feedback))


def parse(element_html: str, data: dict[str, Any]) -> None:
    attrs = Attributes(element_html)
    token = data["submitted_answers"].get(attrs.answers_name)
    if not isinstance(token, str) or not token.strip():
        data["format_errors"][attrs.answers_name] = MISSING_TOKEN
        data["submitted_answers"][attrs.answers_name] = None
        return
    data["submitted_answers"][attrs.answers_name] = token.strip()


def _score_of(percent: int) -> float:
    """``percent`` as a 0..1 score that PrairieLearn shows as ``percent``.

    PrairieLearn's badge rounds ``score * 100`` down, and 0.57 * 100 is
    56.99999999999999: such a score is given as the next float up.
    """
    score = percent / 100
    if math.floor(score * 100) < percent:
        score = math.nextafter(score, 1)
    return score


def grade(element_html: str, data: dict[str, Any]) -> None:
    attrs = Attributes(element_html)
    name = attrs.answers_name
    token = data["submitted_answers"].get(name)

    def no_credit(message: str) -> None:
        data["partial_scores"][name] = {
            "score": 0,
            "weight": attrs.weight,
            "feedback": message,
        }

    uid = _user_uid(data)
    if uid is None:
        no_credit(NO_USER)
        return
    try:
        config = load_config(data)
    except ConfigError:
        no_credit(NOT_CONFIGURED)
        return
    try:
        # Everything checked against comes from PrairieLearn and the
        # question source, never from the submitted answers.
        claims = protocol.verify_score(
            token,
            config["keys"],
            embed=attrs.embed,
            uid=uid,
            variant=str(data["variant_seed"]),
            question=attrs.question,
            course_instance=attrs.course_instance,
            assessment=attrs.assessment,
        )
    except protocol.TokenError as error:
        no_credit(REASONS.get(error.reason, NOT_GENUINE))
        return
    percent = claims["score"]
    data["partial_scores"][name] = {
        "score": _score_of(percent),
        "weight": attrs.weight,
        "feedback": SCORE_FEEDBACK.format(percent=percent),
    }
