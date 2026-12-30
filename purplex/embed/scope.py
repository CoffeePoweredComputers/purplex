"""The only endpoints an embed token may reach (deny by default).

Keys are URL names; the value is the URL keyword argument that must equal the
token's problem slug, or None for endpoints without one. The submit view
checks the problem slug in its body itself (``session_service.
check_submission_request``). Any URL not listed here answers 403 to an embed
token, including views added later. The page reads its problem from
``embed_problem`` (which leaves out an unshown reference solution), never
from ``problem_detail``.
"""

EMBED_ALLOWED_VIEWS: dict[str, str | None] = {
    "problem_hint_availability": "slug",
    "problem_hint_detail": "slug",
    "probe_oracle": "slug",
    "probe_status": "slug",
    "probe_history": "slug",
    # Refute: the input finds its counterexample here before submitting.
    "refute_test": "slug",
    "submit_activity": None,
    "sse_token": None,
    "embed_consent": None,
    "embed_problem": None,
    # Identified (PrairieLearn, LTI) visitors only: the view refuses others.
    "embed_last_submission": None,
    # PrairieLearn visitors only: the view refuses others.
    "embed_score": None,
    # LTI visitors only: the view refuses others.
    "embed_lti_grade": None,
    # Language metadata (labels, editor modes); no user data.
    "programming_languages": None,
}

# Ignores credentials entirely (mints them); an Embed header is not checked.
EMBED_SESSION_VIEW = "embed_session"

# The one view an SSE session token of an embed visitor may reach.
SSE_STREAM_VIEW = "task_stream"
