"""Demo caps against real Redis (db 2): sessions, submissions and probes,
each per visitor or per IP and in total.

Each cap answers 429 with code "demo_limit_reached"; a refused request counts
against no cap; an unreachable Redis refuses the demo (503) and leaves normal
users alone.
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
    RefuteProblemFactory,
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

    def test_refused_requests_do_not_use_up_the_daily_cap(self, settings):
        """A visitor over their own cap cannot exhaust everyone's daily cap."""
        settings.DEMO_SUBMISSIONS_PER_VISITOR = 3
        settings.DEMO_SUBMISSIONS_PER_IP_PER_DAY = 10_000
        settings.DEMO_DAILY_SUBMISSION_CAP = 20
        embed = EmbedFactory()
        _, attacker = visitor(embed)
        statuses = [submit(attacker, embed).status_code for _ in range(25)]
        assert statuses == [202] * 3 + [429] * 22
        _, other = visitor(embed)
        assert submit(other, embed, ip="192.0.2.55").status_code == 202

    def test_refused_by_ip_cap_does_not_use_up_the_daily_cap(self, settings):
        settings.DEMO_SUBMISSIONS_PER_IP_PER_DAY = 2
        settings.DEMO_DAILY_SUBMISSION_CAP = 5
        embed = EmbedFactory()
        statuses = [submit(visitor(embed)[1], embed).status_code for _ in range(10)]
        assert statuses == [202] * 2 + [429] * 8
        others = [
            submit(visitor(embed)[1], embed, ip=f"192.0.2.{i}").status_code
            for i in range(3)
        ]
        assert others == [202, 202, 202]

    def test_ipv6_addresses_count_per_64(self, settings):
        settings.TRUSTED_PROXY_MODE = "cloudflare"
        settings.DEMO_SUBMISSIONS_PER_IP_PER_DAY = 2
        embed = EmbedFactory()

        def from_ip(ip):
            return (
                embed_client(visitor(embed)[1])
                .post(
                    SUBMIT_URL,
                    {"problem_slug": embed.problem.slug, "raw_input": FIXED_CODE},
                    format="json",
                    REMOTE_ADDR="172.18.0.1",
                    HTTP_X_REAL_IP=ip,
                    HTTP_CF_CONNECTING_IP=ip,
                )
                .status_code
            )

        statuses = [from_ip(f"2001:db8:1:2::{i:x}") for i in range(1, 4)]
        assert statuses == [202, 202, 429]
        assert from_ip("2001:db8:1:3::1") == 202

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
        today = demo_limits._today()
        embed = EmbedFactory()
        _, token = visitor(embed)
        seen = []
        original = SubmissionService.create_submission

        def spy(*args, **kwargs):
            seen.append(int(demo_counters.get(demo_limits._key("subs", today))))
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
            demo_limits._key("subs", today),
            demo_limits._key("subs", "ip", "203.0.113.1", today),
            demo_limits._key("subs", "user", user.id),
        ):
            assert 0 < demo_counters.ttl(key) <= 2 * 24 * 60 * 60, key


class TestConcurrency:
    def test_daily_counter_counts_exactly_the_admitted(self, settings, demo_counters):
        """Parallel requests: exactly ``cap`` admitted and counted; the
        refused ones count nothing.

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
        daily = demo_counters.get(demo_limits._key("subs", demo_limits._today()))
        assert int(daily) == 25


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

    def test_per_visitor_probe_cap_does_not_use_up_shared_caps(self, settings):
        settings.DEMO_PROBES_PER_VISITOR = 2
        settings.DEMO_PROBES_PER_IP_PER_DAY = 3
        settings.DEMO_DAILY_PROBE_CAP = 3
        embed = EmbedFactory(problem=ProbeableCodeProblemFactory())
        _, token = visitor(embed)
        _, other = visitor(embed)
        with patch.object(
            ProbeService,
            "execute_probe",
            return_value={"success": True, "result": 4, "probe_status": {}},
        ):
            mine = [
                self._probe(embed_client(token), embed.problem).status_code
                for _ in range(10)
            ]
            response = self._probe(embed_client(token), embed.problem)
            assert response.data["limit"] == "visitor_probes"
            # Same IP, another visitor: only the IP's third probe is left.
            theirs = [
                self._probe(embed_client(other), embed.problem).status_code
                for _ in range(2)
            ]
        assert mine == [200, 200] + [429] * 8
        assert theirs == [200, 429]

    def test_per_ip_probe_cap(self, settings):
        settings.DEMO_PROBES_PER_IP_PER_DAY = 2
        embed = EmbedFactory(problem=ProbeableCodeProblemFactory())
        with patch.object(
            ProbeService,
            "execute_probe",
            return_value={"success": True, "result": 4, "probe_status": {}},
        ):
            statuses = [
                self._probe(embed_client(visitor(embed)[1]), embed.problem).status_code
                for _ in range(3)
            ]
            response = self._probe(embed_client(visitor(embed)[1]), embed.problem)
        assert statuses == [200, 200, 429]
        assert response.data["limit"] == "ip_probes"

    def test_demo_probes_use_the_demo_oracle_pool(self):
        embed = EmbedFactory(problem=ProbeableCodeProblemFactory())
        _, token = visitor(embed)
        with patch(
            "purplex.problems_app.services.oracle_sandbox.run_oracle_sandboxed",
            return_value={"ok": True, "result": 4},
        ) as run:
            response = self._probe(embed_client(token), embed.problem)
        assert response.status_code == 200
        assert run.call_args.kwargs["pool"] == "demo"
        assert run.call_args.kwargs["max_concurrent"] == 1

    def test_normal_probes_use_the_default_oracle_pool(self, settings):
        problem = ProbeableCodeProblemFactory()
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        with patch(
            "purplex.problems_app.services.oracle_sandbox.run_oracle_sandboxed",
            return_value={"ok": True, "result": 4},
        ) as run:
            assert self._probe(client, problem).status_code == 200
        assert run.call_args.kwargs["pool"] == "default"
        assert (
            run.call_args.kwargs["max_concurrent"]
            == settings.PROBE_SANDBOX["MAX_CONCURRENT"]
        )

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
        assert (
            demo_counters.get(demo_limits._key("probes", demo_limits._today())) is None
        )


ORACLE_SOURCE = "purplex.problems_app.services.oracle_sandbox.run_oracle_sandboxed"


class TestRefuteDemoPool:
    """Refute calls the instructor's function (OracleService) in the request for
    both its test step and its submission: demo visitors' runs use the demo
    pool, and their tests count against the demo probe caps."""

    def _test(self, client, problem):
        return client.post(
            f"/api/problems/{problem.slug}/test-counterexample/",
            {"input": {"x": -1}},
            format="json",
        )

    def test_demo_submission_uses_the_demo_oracle_pool(self):
        embed = EmbedFactory(problem=RefuteProblemFactory())
        _, token = visitor(embed)
        with patch(ORACLE_SOURCE, return_value={"ok": True, "result": -2}) as run:
            response = embed_client(token).post(
                SUBMIT_URL,
                {"problem_slug": embed.problem.slug, "raw_input": '{"x": -1}'},
                format="json",
            )
        assert response.status_code == 200, response.data
        assert response.data["claim_disproven"] is True
        assert run.call_args.kwargs["pool"] == "demo"
        assert run.call_args.kwargs["max_concurrent"] == 1

    def test_normal_submission_uses_the_default_oracle_pool(self, settings):
        membership = ProblemSetMembershipFactory(problem=RefuteProblemFactory())
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        with patch(ORACLE_SOURCE, return_value={"ok": True, "result": -2}) as run:
            response = client.post(
                SUBMIT_URL,
                {
                    "problem_slug": membership.problem.slug,
                    "problem_set_slug": membership.problem_set.slug,
                    "raw_input": '{"x": -1}',
                },
                format="json",
            )
        assert response.status_code == 200, response.data
        assert run.call_args.kwargs["pool"] == "default"
        assert (
            run.call_args.kwargs["max_concurrent"]
            == settings.PROBE_SANDBOX["MAX_CONCURRENT"]
        )

    def test_demo_test_uses_the_demo_pool_and_is_capped(self, settings):
        settings.DEMO_PROBES_PER_VISITOR = 1
        embed = EmbedFactory(problem=RefuteProblemFactory())
        _, token = visitor(embed)
        with patch(ORACLE_SOURCE, return_value={"ok": True, "result": -2}) as run:
            first = self._test(embed_client(token), embed.problem)
            second = self._test(embed_client(token), embed.problem)
        assert first.status_code == 200
        assert first.data["claim_disproven"] is True
        assert run.call_count == 1
        assert run.call_args.kwargs["pool"] == "demo"
        assert second.status_code == 429
        assert second.data["code"] == "demo_limit_reached"
        assert second.data["error"] == "Demo limit reached for today."
        assert second.data["limit"] == "visitor_probes"

    def test_normal_tests_use_the_default_pool_and_are_not_counted(
        self, settings, demo_counters
    ):
        settings.DEMO_DAILY_PROBE_CAP = 0
        problem = RefuteProblemFactory()
        client = APIClient()
        client.force_authenticate(UserProfileFactory().user)
        with patch(ORACLE_SOURCE, return_value={"ok": True, "result": -2}) as run:
            assert self._test(client, problem).status_code == 200
        assert run.call_args.kwargs["pool"] == "default"
        assert (
            demo_counters.get(demo_limits._key("probes", demo_limits._today())) is None
        )


class TestSessionCaps:
    SESSION_URL = "/api/embed/session/"

    def _start(self, embed, **meta):
        return (
            APIClient()
            .post(
                self.SESSION_URL, {"public_id": embed.public_id}, format="json", **meta
            )
            .status_code
        )

    def test_hourly_session_cap_across_addresses(self, settings):
        """Bounds user-row growth whatever the client IP handling does."""
        settings.DEMO_SESSIONS_PER_HOUR = 3
        embed = EmbedFactory()
        statuses = [self._start(embed, REMOTE_ADDR=f"198.51.100.{i}") for i in range(5)]
        assert statuses == [201, 201, 201, 429, 429]

    def test_refused_per_ip_sessions_do_not_use_up_the_hourly_cap(self, settings):
        settings.DEMO_SESSIONS_PER_IP_PER_HOUR = 1
        settings.DEMO_SESSIONS_PER_HOUR = 3
        embed = EmbedFactory()
        same = [self._start(embed, REMOTE_ADDR="198.51.100.9") for _ in range(10)]
        assert same == [201] + [429] * 9
        others = [self._start(embed, REMOTE_ADDR=f"192.0.2.{i}") for i in range(2)]
        assert others == [201, 201]

    def test_ipv6_rotation_within_a_64_is_one_address(self, settings):
        settings.TRUSTED_PROXY_MODE = "cloudflare"
        settings.DEMO_SESSIONS_PER_IP_PER_HOUR = 3

        def from_ip(ip):
            return self._start(
                embed,
                REMOTE_ADDR="172.18.0.1",
                HTTP_X_REAL_IP=ip,
                HTTP_CF_CONNECTING_IP=ip,
            )

        embed = EmbedFactory()
        statuses = [from_ip(f"2001:db8:1:2::{i:x}") for i in range(1, 11)]
        assert statuses == [201] * 3 + [429] * 7
        assert from_ip("2001:db8:1:3::1") == 201


class TestIpBucket:
    @pytest.mark.parametrize(
        ("client_ip", "bucket"),
        [
            ("203.0.113.7", "203.0.113.7"),
            ("2001:db8:1:2::1", "2001:db8:1:2::/64"),
            ("2001:db8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::/64"),
            ("::ffff:203.0.113.7", "203.0.113.7"),
            ("not-an-ip", "not-an-ip"),
        ],
    )
    def test_bucket(self, client_ip, bucket):
        assert demo_limits.ip_bucket(client_ip) == bucket
