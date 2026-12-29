"""The only way Purplex sends a request to an LTI platform.

Every call names the registration it is for, and is refused before anything
is sent unless the address is on one of that registration's own origins
(``LtiRegistration.service_origins``) and is https (http only with
LTI_ALLOW_HTTP_PLATFORMS). An address can come from a launch (a line item),
so this is what keeps one from pointing Purplex at some other server.
Redirects are never followed, and answers are limited in size and in time.
``tests/unit/test_lti_architecture.py`` fails if another module of the embed
app sends requests of its own.
"""

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import requests
import urllib3
from django.conf import settings

from purplex.embed.models import LtiRegistration, origin_of

CONNECT_TIMEOUT_SECONDS = 5
# Between two pieces of an answer.
READ_TIMEOUT_SECONDS = 10
# From the start of the request: after that no more of the body is waited for.
# Headers that drip in are not covered here; a sender of grades has a time
# limit of its own for that (tasks.py).
TOTAL_TIMEOUT_SECONDS = 20
MAX_RESPONSE_BYTES = 256 * 1024


class PlatformAddressRefused(Exception):
    """The address is not one of the platform's: nothing was sent."""


class PlatformUnavailable(Exception):
    """The platform gave no usable answer (timeout, connection, size)."""


@dataclass(frozen=True)
class PlatformResponse:
    status: int
    body: bytes

    def json(self) -> Any:
        """The decoded body.

        Raises:
            PlatformUnavailable: It is not JSON.
        """
        try:
            return json.loads(self.body)
        except ValueError as error:
            raise PlatformUnavailable("The answer is not JSON") from error


def _send(
    method: str, url: str, *, headers: Mapping[str, str], data: Any
) -> PlatformResponse:
    """One HTTP request, over the network."""
    give_up_at = time.monotonic() + TOTAL_TIMEOUT_SECONDS
    try:
        with requests.request(
            method,
            url,
            headers=dict(headers),
            data=data,
            timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS),
            allow_redirects=False,
            stream=True,
        ) as response:
            body = b""
            # read1 returns what has arrived. Waiting for full chunks, an
            # answer that drips in would never let the clock be looked at.
            while chunk := response.raw.read1(16 * 1024, decode_content=True):
                body += chunk
                if len(body) > MAX_RESPONSE_BYTES:
                    raise PlatformUnavailable("The answer is too large")
                if time.monotonic() > give_up_at:
                    raise PlatformUnavailable("The answer takes too long")
            return PlatformResponse(response.status_code, body)
    except (requests.RequestException, urllib3.exceptions.HTTPError) as error:
        # The class only: the message can repeat the address with its query.
        raise PlatformUnavailable(type(error).__name__) from error


# What sends a checked request; tests put a fake platform here.
transport = _send


def request(
    registration: LtiRegistration,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    data: Any = None,
) -> PlatformResponse:
    """Send one request to ``registration``'s platform.

    Whatever the status, the answer is returned: a redirect is an answer too.

    Raises:
        PlatformAddressRefused: ``url`` is not on the registration's origins,
            or is not https.
        PlatformUnavailable: No answer, or one that is too large.
    """
    if not _is_platform_address(registration, url):
        raise PlatformAddressRefused(
            f"Not an address of LTI registration {registration.id}"
        )
    return transport(method, url, headers=headers or {}, data=data)


def _is_platform_address(registration: LtiRegistration, url: str) -> bool:
    try:
        scheme, origin = urlsplit(url).scheme, origin_of(url)
    except ValueError:
        return False
    if scheme != "https" and not (
        scheme == "http" and settings.LTI_ALLOW_HTTP_PLATFORMS
    ):
        return False
    # An address with a user name in it has it in its origin too: no match.
    return origin in registration.service_origins
