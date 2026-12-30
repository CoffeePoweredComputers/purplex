"""What an LTI 1.3 platform such as Canvas calls, under /embed/lti/.

- ``login/``: the platform's login request, answered with a page that has the
  browser keep the login state and sends it on to the platform.
- ``launch/``: the platform's form post with the id_token; a verified launch
  is sent on to its embed page (303) with a one-time code.
- ``jwks/``: Purplex's public key.
- ``config.json``: the settings a Canvas administrator pastes.

The first two run inside the course page's iframe, so they may be framed by
the registration's own origins, once it is known whose request it is, and by
nobody before that. They hold no session and their protection against forged
requests is the login state, so they are CSRF-exempt. ``services/lti_service``
does the work.
"""

from csp.constants import HEADER
from csp.utils import build_policy
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import (
    require_http_methods,
    require_POST,
    require_safe,
)

from .models import EmbedMode, LtiRegistration
from .services import lti_keys, lti_oidc, lti_service
from .services.lti_service import LtiNotFound, LtiRefusal
from .views import (
    embed_content_security_policy,
    embed_frame_ancestors,
    page_with_meta,
    read_page,
)

# The login page runs one script and loads nothing else.
_LOGIN_POLICY = {"default-src": ["'none'"], "script-src": ["'self'"]}


def _framed_by(
    response: HttpResponse, registration: LtiRegistration | None, policy: str
) -> HttpResponse:
    """``response`` with ``policy``; without X-Frame-Options (DENY) when the
    registration, whose origins the policy names, is known."""
    response[HEADER] = policy
    if registration is not None:
        response.xframe_options_exempt = True
    return response


def _refusal_page(refusal: LtiRefusal) -> HttpResponse:
    """The embed page showing why the problem does not open."""
    registration = refusal.registration
    reason = "notFound" if isinstance(refusal, LtiNotFound) else "launch"
    html = read_page()
    response = (
        HttpResponse(refusal.message, content_type="text/plain")
        if html is None
        else HttpResponse(
            page_with_meta(html, embed_mode=EmbedMode.LTI.value, embed_error=reason),
            content_type="text/html",
        )
    )
    response.status_code = refusal.status
    origins = registration.origins if registration else None
    return _framed_by(
        response, registration, embed_content_security_policy(EmbedMode.LTI, origins)
    )


def _set_login_cookie(response: HttpResponse, login: lti_service.Login) -> None:
    """The cookie that comes back when the embed page asks for its session, if
    the browser allows it.

    Partitioned (CHIPS): the course page's own copy, which browsers that block
    third-party cookies may still keep. Written out here because Django can
    set ``Partitioned`` only on Python 3.14 and up.
    """
    response["Set-Cookie"] = (
        f"{login.cookie_name}={login.cookie_value}; Path={lti_service.SESSION_PATH}; "
        f"Max-Age={lti_oidc.STATE_TTL_SECONDS}; "
        "Secure; HttpOnly; SameSite=None; Partitioned"
    )


@csrf_exempt
@never_cache
@require_http_methods(["GET", "POST"])
def lti_login(request) -> HttpResponse:
    """Start a launch: keep the state in the browser, go to the platform."""
    params = request.POST if request.method == "POST" else request.GET
    try:
        login = lti_service.begin_login(params)
    except LtiRefusal as refusal:
        return _refusal_page(refusal)
    # A page, not a redirect, also when the platform has no storage: a
    # platform's lti_message_hint can be longer than Django lets a redirect be.
    response = render(request, "embed/lti_login.html", {"login": login})
    _set_login_cookie(response, login)
    ancestors = embed_frame_ancestors(EmbedMode.LTI, login.registration.origins)
    return _framed_by(
        response,
        login.registration,
        build_policy(config={**_LOGIN_POLICY, "frame-ancestors": ancestors}),
    )


@csrf_exempt
@never_cache
@sensitive_post_parameters("id_token", "state")
@require_POST
def lti_launch(request) -> HttpResponse:
    """Finish a launch: check the id_token, go to the embed page."""
    try:
        location = lti_service.complete_launch(
            request.POST.get("state"),
            request.POST.get("id_token"),
            platform_error=request.POST.get("error", ""),
        )
    except LtiRefusal as refusal:
        return _refusal_page(refusal)
    # 303: the browser must not post the id_token again to the embed page.
    return HttpResponseRedirect(location, status=303)


def _only_when_enabled() -> None:
    if not lti_service.enabled():
        raise Http404("Not found")


@require_safe
def lti_jwks(request) -> JsonResponse:
    """Purplex's public key set."""
    _only_when_enabled()
    return JsonResponse(lti_keys.jwks())


@require_safe
def lti_configuration(request) -> JsonResponse:
    """The configuration of a Canvas LTI developer key."""
    _only_when_enabled()
    return JsonResponse(lti_service.canvas_configuration())
