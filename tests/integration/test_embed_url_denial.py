"""Deny by default: an embed token gets 403 on every URL not allowlisted.

Walks every URL pattern the project has, so a view added later is covered
without touching this test (and a pattern this test cannot build a path for
fails it, rather than being skipped).
"""

import re

import pytest
from django.urls import URLPattern, URLResolver, get_resolver, resolve
from django.urls.exceptions import Resolver404
from django.urls.resolvers import RoutePattern

from purplex.embed.scope import EMBED_ALLOWED_VIEWS, EMBED_SESSION_VIEW
from tests.embed_helpers import embed_client, pl_visitor, visitor
from tests.factories import EmbedFactory, PrairieLearnEmbedFactory
from tests.lti_platform import FakePlatform

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

METHODS = ["get", "post", "put", "patch", "delete"]

# A value for each path converter; slugs name a problem outside the scope.
SAMPLES = {
    "int": "1",
    "slug": "not-the-embed-problem",
    "str": "x",
    "path": "x",
    "uuid": "00000000-0000-0000-0000-000000000000",
}


def _route_part(pattern) -> str:
    if isinstance(pattern, RoutePattern):
        return re.sub(
            r"<(?:(\w+):)?\w+>",
            lambda m: SAMPLES[m.group(1) or "str"],
            str(pattern),
        )
    # A regex pattern: take the first alternative of each group and "x" for
    # anything else variable.
    regex = pattern.regex.pattern.lstrip("^").rstrip("$").replace(r"\Z", "")

    def group(match):
        body = match.group(1)
        first = body.split("|")[0]
        return first if re.fullmatch(r"[\w\-]+", first) else "x"

    regex = re.sub(r"\((?:\?P<\w+>)?([^()]*)\)", group, regex)
    regex = re.sub(r"\.\*|\.\+|\[\^/\]\+|\\d\+|\[\^/\.\]\+", "x", regex)
    return regex.replace("\\", "").replace("?", "")


def _leaves(patterns, prefix=""):
    for entry in patterns:
        part = prefix + _route_part(entry.pattern)
        if isinstance(entry, URLResolver):
            yield from _leaves(entry.url_patterns, part)
        elif isinstance(entry, URLPattern):
            yield entry, "/" + part


def all_url_samples():
    """(url name, path) for every pattern; fails on one it cannot build."""
    samples, unbuildable = [], []
    for entry, path in _leaves(get_resolver().url_patterns):
        try:
            resolve(path)
        except Resolver404:
            unbuildable.append((entry.name, str(entry.pattern), path))
            continue
        samples.append((entry.name, path))
    assert not unbuildable, f"Teach this test to build these paths: {unbuildable}"
    return samples


@pytest.fixture(params=["demo", "splice", "pl", "lti"])
def token(settings, request):
    """A valid visitor token of a demo, of a SPLICE, then of a PrairieLearn and
    of an LTI embed (an identified visitor's)."""
    settings.DEMO_EMBED_ENABLED = True
    settings.PRAIRIELEARN_EMBED_ENABLED = True
    if request.param == "pl":
        _, token = pl_visitor(PrairieLearnEmbedFactory())
    elif request.param == "lti":
        platform: FakePlatform = request.getfixturevalue("lti_platform")
        _, token = platform.visitor(platform.embed())
    else:
        _, token = visitor(EmbedFactory(mode=request.param))
    # The token is valid: it reaches its own problem.
    response = embed_client(token).get("/api/embed/problem/")
    assert response.status_code == 200
    return token


def test_the_walk_sees_the_whole_api():
    names = {name for name, _ in all_url_samples()}
    assert {"admin_problem_list", "task_stream", "consent_list", "csrf_token"} <= (
        names
    )
    assert set(EMBED_ALLOWED_VIEWS) <= names
    assert len(names) > 100


def test_allowlisted_names_are_unique():
    names = [name for name, _ in all_url_samples() if name in EMBED_ALLOWED_VIEWS]
    assert len(names) == len(set(names))


def test_every_url_refuses_an_embed_token_unless_allowlisted(token):
    client = embed_client(token)
    let_through = []
    checked = 0
    for name, path in all_url_samples():
        if name == EMBED_SESSION_VIEW:
            continue  # mints tokens; ignores the header (test_embed_api)
        if name in EMBED_ALLOWED_VIEWS and EMBED_ALLOWED_VIEWS[name] is None:
            continue  # no slug to leave the scope with (test_embed_api)
        for method in METHODS:
            response = getattr(client, method)(path)
            checked += 1
            if response.status_code not in (403, 404):
                let_through.append((method.upper(), path, response.status_code))
    assert checked > 500
    assert not let_through, let_through


def test_the_language_preference_endpoint_stays_off_the_allowlist(token):
    """The visitor's language is set once, when the session starts; an embed
    token cannot change it afterwards."""
    assert "language_preference" not in EMBED_ALLOWED_VIEWS
    response = embed_client(token).put(
        "/api/user/me/language/", {"language_preference": "es"}, format="json"
    )
    assert response.status_code == 403
