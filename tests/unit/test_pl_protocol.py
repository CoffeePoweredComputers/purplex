"""The PrairieLearn launch/score token protocol (purplex/embed/pl_protocol.py).

The shared vectors (purplex/embed/pl_protocol_vectors.json) are what the
pl-purplex element's copy of the module must pass too: a change that breaks
them breaks every deployed element.
"""

import ast
import base64
import hashlib
import hmac
import json
import sys
from pathlib import Path

import pytest

from purplex.embed import pl_protocol as p

pytestmark = [pytest.mark.unit]

MODULE = Path(p.__file__)
VECTORS = json.loads((MODULE.parent / "pl_protocol_vectors.json").read_text())
SECRET = VECTORS["secret"]
KID = VECTORS["kid"]
KEYS = {KID: SECRET}
LAUNCH = VECTORS["launch"]
SCORE = VECTORS["score"]


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _retamper(token: str, **changes) -> str:
    """The token with claims changed and the original MAC kept."""
    prefix, body, mac = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    claims.update(changes)
    new_body = _b64(json.dumps(claims, sort_keys=True, separators=(",", ":")).encode())
    return f"{prefix}.{new_body}.{mac}"


# ─── The module stays standalone ─────────────────────────────────────────


def test_imports_only_the_standard_library():
    """The PrairieLearn element carries a verbatim copy: no Purplex, Django
    or third-party import may creep in."""
    tree = ast.parse(MODULE.read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    imported.discard("__future__")
    assert imported <= set(sys.stdlib_module_names), imported


# ─── Shared vectors ──────────────────────────────────────────────────────


def test_derived_keys_match_the_vectors():
    assert (
        p.derive_key(SECRET, p.LAUNCH_KEY_LABEL).hex()
        == VECTORS["derived_keys_hex"]["launch"]
    )
    assert (
        p.derive_key(SECRET, p.SCORE_KEY_LABEL).hex()
        == VECTORS["derived_keys_hex"]["score"]
    )


def test_launch_vector_is_reproduced_byte_for_byte():
    assert p.sign_launch(SECRET, KID, **LAUNCH["input"]) == LAUNCH["token"]


def test_launch_vector_mac_computed_independently():
    """Recompute the MAC with hashlib/hmac only, from the documented format."""
    prefix, body, mac = LAUNCH["token"].split(".")
    key = hmac.new(SECRET.encode(), b"purplex.pl.launch.v1", hashlib.sha256).digest()
    expected = hmac.new(key, f"{prefix}.{body}".encode(), hashlib.sha256).digest()
    assert prefix == "pxl1"
    assert mac == _b64(expected)
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    assert json.dumps(claims, sort_keys=True, separators=(",", ":")) == (
        base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode()
    )


def test_launch_vector_verifies_to_its_claims():
    claims = p.verify_launch(LAUNCH["token"], KEYS, now=LAUNCH["verify_now"])
    assert claims == LAUNCH["claims"]


def test_score_vector_is_reproduced_byte_for_byte():
    assert p.sign_score(SECRET, LAUNCH["claims"], **SCORE["input"]) == SCORE["token"]


def test_score_vector_mac_computed_independently():
    prefix, body, mac = SCORE["token"].split(".")
    key = hmac.new(SECRET.encode(), b"purplex.pl.score.v1", hashlib.sha256).digest()
    expected = hmac.new(key, f"{prefix}.{body}".encode(), hashlib.sha256).digest()
    assert prefix == "pxs1"
    assert mac == _b64(expected)


def test_score_vector_verifies_to_its_claims():
    claims = p.verify_score(
        SCORE["token"], KEYS, now=SCORE["verify_now"], **SCORE["expect"]
    )
    assert claims == SCORE["claims"]
    assert claims["score"] == 85
    # Bound to the launch: same student, variant, question, embed and nonce.
    for field in ("embed", "uid", "variant", "question", "nonce", "kid"):
        assert claims[field] == LAUNCH["claims"][field]


@pytest.mark.parametrize("case", VECTORS["invalid_launches"], ids=lambda c: c["name"])
def test_invalid_launch_vectors_are_refused(case):
    with pytest.raises(p.TokenError) as error:
        p.verify_launch(case["token"], KEYS, now=case["now"])
    assert error.value.reason == case["reason"]


@pytest.mark.parametrize("case", VECTORS["invalid_scores"], ids=lambda c: c["name"])
def test_invalid_score_vectors_are_refused(case):
    with pytest.raises(p.TokenError) as error:
        p.verify_score(case["token"], KEYS, now=case["now"], **case["expect"])
    assert error.value.reason == case["reason"]


# ─── Tampering, field by field ───────────────────────────────────────────


@pytest.mark.parametrize(
    "field",
    [
        "v",
        "kid",
        "embed",
        "uid",
        "variant",
        "question",
        "course_instance",
        "assessment",
        "nonce",
        "iat",
        "exp",
    ],
)
def test_tampering_any_launch_field_breaks_the_signature(field):
    value = LAUNCH["claims"][field]
    changed = value + 1 if isinstance(value, int) else value + "x"
    if field == "kid":
        # Another kid selects another key: unknown here.
        keys = {**KEYS, changed: SECRET + "other"}
    else:
        keys = KEYS
    with pytest.raises(p.TokenError) as error:
        p.verify_launch(
            _retamper(LAUNCH["token"], **{field: changed}),
            keys,
            now=LAUNCH["verify_now"],
        )
    assert error.value.reason == "signature"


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
        "submission",
        "score",
        "iat",
    ],
)
def test_tampering_any_score_field_breaks_the_signature(field):
    value = SCORE["claims"][field]
    changed = (value - 1) if isinstance(value, int) else value + "x"
    with pytest.raises(p.TokenError) as error:
        p.verify_score(
            _retamper(SCORE["token"], **{field: changed}),
            KEYS,
            now=SCORE["verify_now"],
            **SCORE["expect"],
        )
    assert error.value.reason == "signature"


def test_extra_claim_breaks_the_signature():
    with pytest.raises(p.TokenError):
        p.verify_launch(
            _retamper(LAUNCH["token"], admin=True), KEYS, now=LAUNCH["verify_now"]
        )


# ─── Other checks ────────────────────────────────────────────────────────


def test_lookup_may_be_a_function():
    claims = p.verify_launch(
        LAUNCH["token"], lambda kid: KEYS.get(kid), now=LAUNCH["verify_now"]
    )
    assert claims["uid"] == LAUNCH["input"]["uid"]


def test_peek_kid_reads_without_verifying():
    assert p.peek_kid(LAUNCH["token"]) == KID
    assert p.peek_kid("garbage") is None
    assert p.peek_kid(None) is None


def test_launch_is_good_until_its_expiry_plus_leeway():
    exp = LAUNCH["claims"]["exp"]
    p.verify_launch(LAUNCH["token"], KEYS, now=exp + p.CLOCK_LEEWAY_SECONDS - 1)
    with pytest.raises(p.TokenError):
        p.verify_launch(LAUNCH["token"], KEYS, now=exp + p.CLOCK_LEEWAY_SECONDS)


@pytest.mark.parametrize(
    "overrides",
    [
        {"uid": ""},
        {"variant": ""},
        {"embed": ""},
        {"uid": "x" * 256},
        {"nonce": "short"},
        {"nonce": "has spaces in it, sixteen+"},
        {"ttl": p.MAX_LAUNCH_TTL_SECONDS + 1},
        {"ttl": 0},
    ],
)
def test_sign_launch_refuses_bad_input(overrides):
    fields = {**LAUNCH["input"], **overrides}
    with pytest.raises(p.TokenError):
        p.sign_launch(SECRET, KID, **fields)


@pytest.mark.parametrize("score", [-1, 101, 50.5, True, "80"])
def test_sign_score_refuses_bad_scores(score):
    with pytest.raises(p.TokenError):
        p.sign_score(SECRET, LAUNCH["claims"], score=score, submission="s")


@pytest.mark.parametrize(
    "token",
    [
        None,
        42,
        "",
        "pxl1..",
        "pxl1.!!!.abc",
        "pxl1." + _b64(b"[1,2]") + ".abc",
        "pxl1." + _b64(b"not json") + ".abc",
        "x" * (p.MAX_TOKEN_CHARS + 1),
    ],
)
def test_malformed_tokens_are_refused(token):
    with pytest.raises(p.TokenError):
        p.verify_launch(token, KEYS, now=LAUNCH["verify_now"])


def test_non_canonical_base64_is_refused():
    prefix, body, mac = LAUNCH["token"].split(".")
    with pytest.raises(p.TokenError):
        p.verify_launch(f"{prefix}.{body}=.{mac}", KEYS, now=LAUNCH["verify_now"])


def test_score_without_age_limit_accepts_old_tokens():
    p.verify_score(
        SCORE["token"],
        KEYS,
        now=SCORE["verify_now"] + 10 * p.DEFAULT_SCORE_MAX_AGE_SECONDS,
        max_age=None,
        **SCORE["expect"],
    )
