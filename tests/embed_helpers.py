"""Shared helpers for the embed tests."""

from unittest.mock import MagicMock

from rest_framework.test import APIClient

from purplex.embed.services import token_service
from purplex.problems_app.services import test_grading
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


def pl_key(embed):
    """The newest active key of a PrairieLearn embed's integration."""
    return embed.pl_integration.keys.filter(active=True).order_by("-id").first()


def pl_launch(embed, key=None, **overrides) -> str:
    """A signed launch token for ``embed`` (as the pl-purplex element signs)."""
    from purplex.embed import pl_protocol

    key = key or pl_key(embed)
    fields = {
        "embed": embed.public_id,
        "uid": "student@example.edu",
        "variant": "4242",
        "question": "purplex/q1",
        "course_instance": "ci1",
        "assessment": "hw1",
    }
    fields.update(overrides)
    return pl_protocol.sign_launch(key.secret, key.key_id, **fields)


def pl_visitor(embed, **launch_overrides):
    """A verified PrairieLearn student of ``embed``: (user, token)."""
    from purplex.embed.services import prairielearn_service
    from purplex.users_app.repositories import UserRepository

    session = prairielearn_service.start_session(
        embed, pl_launch(embed, **launch_overrides)
    )
    claims = token_service.decode(session["token"])
    return UserRepository.get_with_profile(int(claims["sub"])), session["token"]


def fake_sandbox():
    """A sandbox that runs nothing: every answer returns the expected outputs,
    or nothing while ``correct`` is False. Graded on the host, like the real
    one."""
    service = MagicMock(correct=True)

    def test_solution(code, function_name, test_cases, **kwargs):
        records = {
            i: {"value": tc["expected_output"] if service.correct else None}
            for i, tc in enumerate(test_cases)
        }
        return test_grading.grade(test_cases, records, function_name)

    service.test_solution.side_effect = test_solution
    return service
