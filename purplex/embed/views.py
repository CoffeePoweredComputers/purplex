"""The page an outside site frames: /embed/<public_id>/.

Every other Purplex response forbids framing (X-Frame-Options DENY from
Django, SAMEORIGIN from nginx). This one is meant to be framed by any HTTPS
site, so it drops X-Frame-Options and states who may frame it with the
Content-Security-Policy frame-ancestors directive instead. nginx serves it
from its own ``location /embed/`` without the server-level X-Frame-Options
(nginx/sites-available/app.conf).

For now the body is a placeholder and any well-formed id is served while the
flag is on: the Embed model and the id lookup arrive in a later step, and the
Vite embed entry replaces the body after that.
"""

from csp.constants import HEADER
from csp.utils import build_policy
from django.conf import settings
from django.http import Http404, HttpResponse
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_GET

# Local origins the cross-site test harness frames the embed from. Only
# allowed when DEBUG is on.
DEBUG_FRAME_ANCESTORS = ("http://localhost:*", "http://127.0.0.1:*")

PLACEHOLDER_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Purplex</title>
</head>
<body>
<p>Purplex embed</p>
</body>
</html>
"""


def embed_frame_ancestors() -> list[str]:
    """Origins allowed to frame a demo embed: any HTTPS site."""
    sources = ["https:"]
    if settings.DEBUG:
        sources.extend(DEBUG_FRAME_ANCESTORS)
    return sources


def embed_content_security_policy() -> str:
    """The site's policy (if any) with frame-ancestors set for embeds.

    CSPMiddleware does not overwrite a header the view already set, so the
    rest of the site keeps the configured policy unchanged.
    """
    policy = getattr(settings, "CONTENT_SECURITY_POLICY", None) or {}
    directives = dict(policy.get("DIRECTIVES", {}))
    directives["frame-ancestors"] = embed_frame_ancestors()
    return build_policy(config=directives)


@require_GET
@xframe_options_exempt
def embed_page(request, public_id: str) -> HttpResponse:
    """Serve the embed page, or 404 while DEMO_EMBED_ENABLED is off."""
    if not settings.DEMO_EMBED_ENABLED:
        raise Http404("Not found")
    response = HttpResponse(PLACEHOLDER_HTML, content_type="text/html")
    response[HEADER] = embed_content_security_policy()
    return response
