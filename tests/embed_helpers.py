"""Shared helpers for the embed tests."""

from rest_framework.test import APIClient

from purplex.embed.services import token_service
from tests.factories import UserProfileFactory


def visitor(embed):
    """A demo visitor of ``embed``: (user, token)."""
    user = UserProfileFactory(demo=True).user
    token = token_service.mint(
        user.id, embed.public_id, {"problem": embed.problem.slug, "mode": embed.mode}
    )
    return user, token


def embed_client(token: str) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Embed {token}")
    return client
