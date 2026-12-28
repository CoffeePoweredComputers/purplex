"""Keep the credentials of an embed launch out of Sentry events.

Sentry's own scrubber already drops passwords, cookies and headers; these are
the names and requests it does not know.
"""

from typing import Any
from urllib.parse import urlsplit

# Form fields, local variables and settings that hold a launch credential.
LAUNCH_SECRET_NAMES = (
    "id_token",
    "signed_state",
    "launch_code",
    "authorize_url",
    "login_hint",
    "message_hint",
    "lti_message_hint",
    "pem",
    "LTI_TOOL_PRIVATE_KEY",
)

# Requests whose whole body is a launch credential (LTI and PrairieLearn).
_LAUNCH_PATHS = ("/embed/lti/", "/api/embed/session/")


def without_launch_secrets(event: dict[str, Any]) -> dict[str, Any]:
    """``event`` without the body and query of a launch request."""
    request = event.get("request") or {}
    if urlsplit(request.get("url") or "").path.startswith(_LAUNCH_PATHS):
        for field in ("data", "query_string"):
            request.pop(field, None)
    return event
