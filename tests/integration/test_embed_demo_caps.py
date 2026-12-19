"""Demo caps against real Redis (db 2): per visitor, per IP, daily, probes.

Each cap answers 429 with code "demo_limit_reached"; an unreachable Redis
refuses the demo (503) and leaves normal users alone.
"""

import threading
from unittest.mock import patch

import pytest
import redis
from rest_framework.test import APIClient

from purplex.embed.services import demo_limits
from purplex.problems_app.services.probe_service import ProbeService
from purplex.problems_app.tasks.pipeline import execute_debug_fix_pipeline
from purplex.submissions.models import Submission
from purplex.submissions.services import SubmissionService
from tests.embed_helpers import embed_client, visitor
from tests.factories import (
    DebugFixProblemFactory,
    EmbedFactory,
    ProbeableCodeProblemFactory,
    ProblemSetMembershipFactory,
    UserProfileFactory,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.django_db,
    pytest.mark.usefixtures("demo_counters"),
]

SUBMIT_URL = "/api/submit/"
FIXED_CODE = "def add(a, b):\n    return a + b"
UNREACHABLE = redis.Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2)


@pytest.fixture(autouse=True)
def demo_on(settings):
    settings.DEMO_EMBED_ENABLED = True
    with (
        patch(
            "purplex.embed.services.session_service.demo_queue_is_healthy",
            return_value=True,
        ),
        patch.object(execute_debug_fix_pipeline, "apply_async") as apply_async,
    ):
        apply_async.return_value.id = "task-id"
        yield


def submit(token, embed, ip="203.0.113.1"):
    return embed_client(token).post(
        SUBMIT_URL,
        {"problem_slug": embed.problem.slug, "raw_input": FIXED_CODE},
        format="json",
        REMOTE_ADDR=ip,
    )


class TestSubmissionCaps:
    def test_per_visitor_cap(self, settings):
        settings.DEMO_SUBMISSIONS_PER_VISITOR = 2
        embed = EmbedFactory()
        _, token = visitor(embed)
        statuses = [submit(token, embed).status_code for _ in range(3)]
        assert statuses == [202, 202, 429]
        # A new visitor from the same address is not affected.
        _, other = visitor(embed)
        assert submit(other, embed).status_code == 202

    def test_per_ip_daily_cap(self, settings):
        settings.DEMO_SUBMISSIONS_PER_IP_PER_DAY = 2
        embed = EmbedFactory()
        statuses = [submit(visitor(embed)[1], embed).status_code for _ in range(3)]
        assert statuses == [202, 202, 429]
        assert submit(visitor(embed)[1], embed, ip="203.0.113.2").status_code == 202

    def test_daily_cap_across_visitors_and_ips(self, settings):
        settings.DEMO_DAILY_SUBMISSION_CAP = 2
        embed = EmbedFactory()
        statuses = [
            submit(visitor(embed)[1], embed, ip=f"203.0.113.{i}").status_code
            for i in range(3)
        ]
        assert statuses == [202, 202, 429]

    def test_cap_response_and_no_row(self, settings):
        settings.DEMO_DAILY_SUBMISSION_CAP = 0
        embed = EmbedFactory()
        response = submit(visitor(embed)[1], embed)
        assert response.status_code == 429
        assert response.data == {
            "error": "Demo limit reached for today.",
            "code": "demo_limit_reached",
            "limit": "daily_submissions",
        }
        assert Submission.objects.count() == 0

    def test_daily_counter_is_counted_before_the_row_exists(self, demo_counters):
        embed = EmbedFactory()
        _, token = visitor(embed)
        seen = []
        original = SubmissionService.create_submission

        def spy(*args, **kwargs):
            seen.append(int(demo_counters.get(f"demo:subs:{demo_limits._today()}")))
            return original(*args, **kwargs)

        with patch.object(SubmissionService, "create_submission", side_effect=spy):
            assert submit(token, embed).status_code == 202
        assert seen == [1]

    def test_counters_expire(self, demo_counters):
        embed = EmbedFactory()
        user, token = visitor(embed)
        submit(token, embed)
        today = demo_limits._today()
        for key in (
            f"demo:subs:{today}",
            f"demo:subs:ip:203.0.113.1:{today}",
            f"demo:subs:user:{user.id}",
        ):
            assert 0 < demo_counters.ttl(key) <= 2 * 24 * 60 * 60, key


class TestConcurrency:
    def test_daily_counter_never_undercounts(self, settings, demo_counters):
        """Parallel requests: exactly ``cap`` admitted, every one counted.

        12 threads (inside the rate-limit client's pool of 20 connections),
        5 attempts each, all released at once.
        """
        settings.DEMO_DAILY_SUBMISSION_CAP = 25
        settings.DEMO_SUBMISSIONS_PER_VISITOR = 1000
        settings.DEMO_SUBMISSIONS_PER_IP_PER_DAY = 1000
        threads_count, per_thread = 12, 5
        admitted, refused, errors = [], [], []
        start = threading.Barrier(threads_count)

        def run(thread_index):
            start.wait()
            for attempt in range(per_thread):
                try:
                    demo_limits.count_submission(
                        thread_index * per_thread + attempt, "198.51.100.1"
                    )
                    admitted.append(1)
                except demo_limits.DemoLimitReached:
                    refused.append(1)
                except Exception as error:  # noqa: BLE001 - reported below
                    errors.append(error)

        threads = [
            threading.Thread(target=run, args=(n,)) for n in range(threads_count)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        attempts = threads_count * per_thread
        assert errors == []
        assert len(admitted) == 25
        assert len(refused) == attempts - 25
        assert int(demo_counters.get(f"demo:subs:{demo_limits._today()}")) == attempts


class TestRedisDown:
    def test_demo_submission_fails_closed(self):
        embed = EmbedFactory()
        _, token = visitor(embed)
        with patch.object(
            demo_limits, "get_rate_limit_client", return_value=UNREACHABLE
        ):
            response = submit(token, embed)
        assert response.status_code == 503
        assert response.data["code"] == "demo_unavailable"
        assert Submission.objects.count() == 0

    def test_normal_users_are_unaffected(self):
        membership = ProblemSetMembershipFactory(problem=DebugFixProblemFactory())
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        with patch.object(
            demo_limits, "get_rate_limit_client", return_value=UNREACHABLE
        ) as limits:
            response = client.post(
                SUBMIT_URL,
                {
                    "problem_slug": membership.problem.slug,
                    "problem_set_slug": membership.problem_set.slug,
                    "raw_input": FIXED_CODE,
                },
                format="json",
            )
        assert response.status_code == 202
        limits.assert_not_called()

    def test_demo_probe_fails_closed(self):
        embed = EmbedFactory(problem=ProbeableCodeProblemFactory())
        _, token = visitor(embed)
        with patch.object(
            demo_limits, "get_rate_limit_client", return_value=UNREACHABLE
        ):
            response = embed_client(token).post(
                f"/api/problems/{embed.problem.slug}/probe/",
                {"input": {"x": 2}},
                format="json",
            )
        assert response.status_code == 503


class TestProbeCap:
    def _probe(self, client, problem):
        return client.post(
            f"/api/problems/{problem.slug}/probe/", {"input": {"x": 2}}, format="json"
        )

    def test_daily_probe_cap(self, settings):
        settings.DEMO_DAILY_PROBE_CAP = 2
        embed = EmbedFactory(problem=ProbeableCodeProblemFactory())
        _, token = visitor(embed)
        with patch.object(
            ProbeService,
            "execute_probe",
            return_value={"success": True, "result": 4, "probe_status": {}},
        ) as probe:
            statuses = [
                self._probe(embed_client(token), embed.problem).status_code
                for _ in range(3)
            ]
        assert statuses == [200, 200, 429]
        assert probe.call_count == 2

    def test_normal_probes_are_not_counted(self, settings, demo_counters):
        settings.DEMO_DAILY_PROBE_CAP = 0
        problem = ProbeableCodeProblemFactory()
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        with patch.object(
            ProbeService,
            "execute_probe",
            return_value={"success": True, "result": 4, "probe_status": {}},
        ):
            assert self._probe(client, problem).status_code == 200
        assert demo_counters.get(f"demo:probes:{demo_limits._today()}") is None
