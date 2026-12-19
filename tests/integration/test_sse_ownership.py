"""SSE task streams: only the user who submitted may stream a task.

Before this check, any authenticated user (or anyone holding any user's SSE
token) could stream any task's events, including its result, by id.
"""

from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import resolve

from purplex.problems_app.services.task_ownership_service import (
    submission_context_key,
)
from purplex.problems_app.views import sse
from purplex.users_app.services.authentication_service import AuthenticationService
from tests.factories import EmbedFactory, SubmissionFactory, UserProfileFactory

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


def stream_url(task_id, user):
    token = AuthenticationService.create_sse_session(user)
    return f"/api/tasks/{task_id}/stream/?sse_token={token}"


def own_task(user, task_id):
    """What the submit view caches before queueing a task."""
    cache.set(submission_context_key(task_id), {"user_id": user.id}, 60)


@pytest.fixture
def finished_task():
    """The task is already done: the stream sends its result and ends."""
    result = MagicMock()
    result.ready.return_value = True
    result.successful.return_value = True
    result.result = {"score": 100}
    with (
        patch.object(sse, "AsyncResult", return_value=result),
        patch.object(sse.redis, "Redis"),
    ):
        yield


@pytest.fixture
def silent_task():
    """The task never reports: the stream runs until its deadline."""
    result = MagicMock()
    result.ready.return_value = False
    with (
        patch.object(sse, "AsyncResult", return_value=result),
        patch.object(sse.redis, "Redis") as client,
    ):
        client.return_value.pubsub.return_value.get_message.return_value = None
        yield


def body(response) -> str:
    return b"".join(response.streaming_content).decode()


@pytest.mark.usefixtures("finished_task")
class TestOwnership:
    def test_owner_streams_their_task(self):
        user = UserProfileFactory().user
        own_task(user, "task-a")
        response = Client().get(stream_url("task-a", user))
        assert response.status_code == 200
        assert "event: completed" in body(response)

    def test_another_user_is_refused(self):
        owner, other = UserProfileFactory().user, UserProfileFactory().user
        own_task(owner, "task-b")
        response = Client().get(stream_url("task-b", other))
        assert response.status_code == 403

    def test_unknown_task_is_refused(self):
        user = UserProfileFactory().user
        response = Client().get(stream_url("never-submitted", user))
        assert response.status_code == 403

    def test_owner_found_from_the_submission_after_the_cache_expires(self):
        submission = SubmissionFactory(celery_task_id="task-c")
        cache.delete(submission_context_key("task-c"))
        response = Client().get(stream_url("task-c", submission.user))
        assert response.status_code == 200
        other = UserProfileFactory().user
        assert Client().get(stream_url("task-c", other)).status_code == 403

    def test_embed_visitor_streams_only_their_own_task(self):
        visitor = UserProfileFactory(demo=True).user
        other_visitor = UserProfileFactory(demo=True).user
        own_task(visitor, "task-d")
        assert Client().get(stream_url("task-d", visitor)).status_code == 200
        assert Client().get(stream_url("task-d", other_visitor)).status_code == 403

    def test_embed_visitor_cannot_stream_a_normal_users_task(self):
        student = UserProfileFactory().user
        own_task(student, "task-e")
        visitor = UserProfileFactory(demo=True).user
        assert Client().get(stream_url("task-e", visitor)).status_code == 403

    def test_batch_stream_requires_owning_every_task(self):
        """Through the URL: the batch route is not shadowed by the
        single-task route (which would read task id "batch")."""
        user, other = UserProfileFactory().user, UserProfileFactory().user
        own_task(user, "mine")
        own_task(other, "theirs")
        token = AuthenticationService.create_sse_session(user)

        def get(task_ids):
            return Client().get(
                "/api/tasks/batch/stream/", {"sse_token": token, "task_ids": task_ids}
            )

        assert resolve("/api/tasks/batch/stream/").url_name == "task_batch_stream"
        assert get("mine,theirs").status_code == 403
        response = get("mine")
        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/event-stream")

    def test_embed_visitor_cannot_open_the_batch_stream(self, settings):
        """Embed visitors' SSE tokens reach the single-task stream only."""
        settings.DEMO_EMBED_ENABLED = True
        visitor = UserProfileFactory(demo=True).user
        own_task(visitor, "task-v")
        token = AuthenticationService.create_sse_session(visitor)
        response = Client().get(
            "/api/tasks/batch/stream/", {"sse_token": token, "task_ids": "task-v"}
        )
        assert response.status_code == 403

    def test_embed_token_header_cannot_open_streams(self, settings):
        """Streams take SSE tokens only; an Embed header is denied."""
        settings.DEMO_EMBED_ENABLED = True
        from tests.embed_helpers import visitor

        user, token = visitor(EmbedFactory())
        own_task(user, "task-f")
        response = Client().get(
            "/api/tasks/task-f/stream/", HTTP_AUTHORIZATION=f"Embed {token}"
        )
        assert response.status_code == 403


@pytest.mark.usefixtures("silent_task")
class TestLifetime:
    def test_limits(self, settings):
        assert sse.max_stream_seconds(UserProfileFactory().user) == 3600
        assert sse.max_stream_seconds(UserProfileFactory(demo=True).user) == 600

    def test_embed_visitor_stream_ends_at_its_deadline(self, settings):
        settings.DEMO_SSE_MAX_STREAM_SECONDS = 0
        visitor = UserProfileFactory(demo=True).user
        own_task(visitor, "task-g")
        text = body(Client().get(stream_url("task-g", visitor)))
        assert "event: connected" in text
        assert "event: timeout" in text

    def test_normal_stream_waits_for_messages_until_its_deadline(self, settings):
        settings.SSE_MAX_STREAM_SECONDS = 0.3
        user = UserProfileFactory().user
        own_task(user, "task-h")
        text = body(Client().get(stream_url("task-h", user)))
        assert text.count("event: timeout") == 1


class TestPubsubMessages:
    def test_yields_messages_then_none_at_the_deadline(self):
        pubsub = MagicMock()
        pubsub.get_message.side_effect = [{"type": "message"}, None] + [None] * 100
        with patch.object(sse.time, "monotonic", side_effect=[0, 1, 2, 9999]):
            items = list(sse.pubsub_messages(pubsub, max_seconds=10))
        assert items == [{"type": "message"}, None]

    def test_waits_at_most_poll_seconds_per_call(self):
        pubsub = MagicMock()
        pubsub.get_message.return_value = None
        with patch.object(sse.time, "monotonic", side_effect=[0, 0, 9999]):
            list(sse.pubsub_messages(pubsub, max_seconds=600))
        assert pubsub.get_message.call_args.kwargs["timeout"] == sse.POLL_SECONDS
