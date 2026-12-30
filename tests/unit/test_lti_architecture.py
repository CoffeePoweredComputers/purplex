"""One way to call an LTI platform: ``lti_http.request``.

A launch can carry addresses (a gradebook column's), so every request Purplex
sends for the embed app goes through the one function that checks the address
against the registration and sets the timeouts. Static AST checks, run with
``pytest -m architecture``.
"""

import ast

import pytest

from tests.unit.test_oracle_architecture import PURPLEX, imported

pytestmark = [pytest.mark.unit, pytest.mark.architecture]

EMBED = PURPLEX / "embed"
LTI_HTTP = EMBED / "services" / "lti_http.py"

# Packages that open connections.
HTTP_CLIENTS = {
    "aiohttp",
    "http.client",
    "httpx",
    "requests",
    "socket",
    "urllib.request",
    "urllib3",
}


def http_clients(source: str) -> set[str]:
    """The packages above that a module imports, in any spelling."""
    return {
        client
        for client in HTTP_CLIENTS
        for name in imported(ast.parse(source))
        if name == client or name.startswith(f"{client}.")
    }


def test_only_lti_http_sends_requests():
    offenders = {
        path.relative_to(PURPLEX).as_posix(): sorted(found)
        for path in EMBED.rglob("*.py")
        if path != LTI_HTTP
        and (found := http_clients(path.read_text(encoding="utf-8")))
    }
    assert not offenders, f"Use lti_http.request instead: {offenders}"


def test_lti_http_sends_only_through_its_check():
    """``_send`` is reached only as ``transport``, and only ``request`` calls
    that, after the address check."""
    tree = ast.parse(LTI_HTTP.read_text(encoding="utf-8"))
    callers = {
        function.name
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"transport", "_send"}
    }
    assert callers == {"request"}
    for path in EMBED.rglob("*.py"):
        if path != LTI_HTTP:
            source = path.read_text(encoding="utf-8")
            assert "lti_http.transport" not in source, path
            assert "lti_http._send" not in source, path


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("import requests", {"requests"}),
        ("from requests import get", {"requests"}),
        ("import urllib.request", {"urllib.request"}),
        ("from urllib import request", {"urllib.request"}),
        ("from urllib.parse import urlsplit", set()),
        ("from .lti_http import request", set()),
    ],
)
def test_the_check_sees_every_spelling(source, found):
    assert http_clients(source) == found
