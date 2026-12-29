"""Keep the credentials of an embed launch, and those Purplex uses with an LTI
platform, out of Sentry events.

Sentry's own scrubber already drops passwords, cookies and headers; these are
the names and requests it does not know. It goes by the names of variables, so
an event of a launch request, or of the LTI services anywhere (a grade is sent
by a worker), loses all of its local variables instead: there the credentials,
and the person's name and email, are in ones called ``data``, ``state`` or
``claims``.
"""

from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

# Form fields, local variables and settings that hold a credential.
LAUNCH_SECRET_NAMES = (
    "id_token",
    "signed_state",
    "launch_code",
    "authorize_url",
    "login_hint",
    "message_hint",
    "lti_message_hint",
    "client_assertion",
    "access_token",
    "pem",
    "LTI_TOOL_PRIVATE_KEY",
)

# Requests whose whole body is a launch credential (LTI and PrairieLearn).
_LAUNCH_PATHS = ("/embed/lti/", "/api/embed/session/")
# Code whose local variables hold credentials wherever it runs.
_LTI_MODULES = "purplex.embed.services.lti_"


def _stack_frames(event: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for part in ("exception", "threads"):
        for value in (event.get(part) or {}).get("values") or []:
            yield from (value.get("stacktrace") or {}).get("frames") or []


def without_launch_secrets(event: dict[str, Any]) -> dict[str, Any]:
    """``event`` without the body and query of a launch request, and without
    local variables if it is of one or comes from the LTI services."""
    request = event.get("request") or {}
    frames = list(_stack_frames(event))
    is_launch = urlsplit(request.get("url") or "").path.startswith(_LAUNCH_PATHS)
    if is_launch:
        for field in ("data", "query_string"):
            request.pop(field, None)
    if is_launch or any(
        (frame.get("module") or "").startswith(_LTI_MODULES) for frame in frames
    ):
        for frame in frames:
            frame.pop("vars", None)
    return event
