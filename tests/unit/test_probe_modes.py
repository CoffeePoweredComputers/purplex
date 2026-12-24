"""The three probe modes: how many questions a student may ask, and when.

The timed refill runs against real Redis with the clock replaced, so each test
sits exactly on the instant it is about.
"""

import importlib
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import redis
from django.apps import apps
from django.core.exceptions import ValidationError

from purplex.problems_app import probe_modes
from purplex.problems_app.serializers import (
    AdminProbeableCodeProblemSerializer,
    AdminProbeableSpecProblemSerializer,
)
from purplex.problems_app.services.admin_service import AdminProblemService
from purplex.problems_app.services.probe_service import ProbeService
from tests.factories import ProbeableCodeProblemFactory, ProbeableSpecProblemFactory

pytestmark = [pytest.mark.unit, pytest.mark.django_db]

USER = 7
CAP = 3
REFILL = 60

both_factories = pytest.mark.parametrize(
    "factory",
    [ProbeableCodeProblemFactory, ProbeableSpecProblemFactory],
    ids=["probeable_code", "probeable_spec"],
)
both_serializers = pytest.mark.parametrize(
    "serializer_class, factory",
    [
        (AdminProbeableCodeProblemSerializer, ProbeableCodeProblemFactory),
        (AdminProbeableSpecProblemSerializer, ProbeableSpecProblemFactory),
    ],
    ids=["probeable_code", "probeable_spec"],
)


def rules(mode, **settings):
    return SimpleNamespace(
        **{
            "id": 1,
            "probe_mode": mode,
            "max_probes": CAP,
            "refill_seconds": REFILL,
            "cooldown_attempts": 1,
            "cooldown_refill": 2,
            "probe_first_reminder": False,
            **settings,
        }
    )


class Clock:
    """The probe clock, moved by hand."""

    def __init__(self):
        self.ms = 1_800_000_000_000

    def advance(self, seconds):
        self.ms += round(seconds * 1000)


@pytest.fixture
def clock():
    hand = Clock()
    with patch.object(ProbeService, "_now_ms", side_effect=lambda: hand.ms):
        yield hand


def take(problem, times=1):
    return [ProbeService._take_probe(problem, USER) for _ in range(times)]


def status(problem):
    return ProbeService.get_probe_status(problem, USER)


def left(problem):
    """(probes left, seconds until the next one comes back)."""
    now = status(problem)
    return now["remaining"], now["seconds_to_next_probe"]


class TestTimedRefill:
    def test_starts_full(self, clock):
        assert status(rules("timed")) == {
            "mode": "timed",
            "remaining": CAP,
            "used": 0,
            "max_probes": CAP,
            "can_probe": True,
            "refill_seconds": REFILL,
            "seconds_to_next_probe": None,
            "message": "3 questions left",
        }

    def test_an_empty_bucket_refuses_and_says_when(self, clock):
        problem = rules("timed")
        assert take(problem, CAP + 1) == [True] * CAP + [False]
        now = status(problem)
        assert (now["can_probe"], now["remaining"]) == (False, 0)
        assert now["seconds_to_next_probe"] == REFILL
        assert now["used"] == CAP

    def test_a_probe_comes_back_at_the_exact_instant_and_not_before(self, clock):
        problem = rules("timed")
        take(problem, CAP)
        clock.advance(REFILL - 0.001)
        assert left(problem) == (0, 1)
        assert take(problem) == [False]
        clock.advance(0.001)
        assert left(problem) == (1, REFILL)
        assert take(problem) == [True]
        assert take(problem) == [False]

    def test_probes_come_back_one_per_interval_up_to_the_cap(self, clock):
        problem = rules("timed")
        take(problem, CAP)
        seen = []
        for _ in range(CAP + 2):
            clock.advance(REFILL)
            seen.append(left(problem))
        assert seen == [(1, 60), (2, 60), (3, None), (3, None), (3, None)]
        # Time spent full is not saved up.
        assert take(problem, CAP + 1) == [True] * CAP + [False]

    def test_probing_does_not_restart_the_interval(self, clock):
        problem = rules("timed")
        take(problem)
        clock.advance(40)
        take(problem)
        assert left(problem) == (1, 20)
        clock.advance(20)
        assert left(problem) == (2, 60)

    def test_refused_probes_do_not_delay_the_refill(self, clock):
        problem = rules("timed")
        take(problem, CAP)
        for _ in range(5):
            clock.advance(10)
            assert take(problem) == [False]
        clock.advance(10)
        assert take(problem) == [True]

    def test_a_long_absence_fills_the_bucket(self, clock):
        problem = rules("timed")
        take(problem, CAP)
        clock.advance(REFILL * 1000 + 17)
        assert left(problem) == (CAP, None)

    def test_a_clock_that_goes_back_neither_refills_nor_locks(self, clock):
        problem = rules("timed")
        take(problem, CAP)
        clock.advance(-3600)
        assert left(problem) == (0, REFILL)
        assert take(problem) == [False]
        clock.advance(REFILL)
        assert take(problem) == [True]

    def test_an_unanswered_probe_is_given_back(self, clock):
        problem = rules("timed")
        take(problem, 2)
        clock.advance(10)
        take(problem)
        ProbeService._return_probe(problem, USER)
        assert left(problem) == (1, 50)
        assert status(problem)["used"] == 2

    def test_giving_back_never_exceeds_the_cap(self, clock):
        problem = rules("timed")
        take(problem)
        clock.advance(REFILL)
        ProbeService._return_probe(problem, USER)
        assert left(problem) == (CAP, None)

    def test_new_settings_apply_at_once(self, clock):
        take(rules("timed"), CAP)
        assert left(rules("timed", max_probes=5)) == (2, REFILL)
        assert left(rules("timed", refill_seconds=10)) == (0, 10)
        # A lower cap does not leave a debt to wait off.
        clock.advance(REFILL)
        assert left(rules("timed", max_probes=1)) == (1, None)

    def test_each_student_and_problem_has_its_own_bucket(self, clock):
        take(rules("timed"), CAP)
        assert left(rules("timed", id=2)) == (CAP, None)
        assert ProbeService._take_probe(rules("timed"), USER + 1)

    def test_a_stored_cap_of_zero_still_gives_a_probe_back(self, clock):
        """Rows written without validation cannot lock a student out."""
        problem = rules("timed", max_probes=0)
        assert take(problem, 2) == [True, False]
        clock.advance(REFILL)
        assert take(problem) == [True]


class TestSubmitToRefill:
    def test_budget_refills_with_submissions(self):
        problem = rules("cooldown", cooldown_attempts=2)
        assert take(problem, CAP + 1) == [True] * CAP + [False]
        assert status(problem)["submissions_to_next_refill"] == 2
        ProbeService.record_submission(problem.id, USER)
        assert take(problem) == [False]
        assert status(problem)["submissions_to_next_refill"] == 1
        ProbeService.record_submission(problem.id, USER)
        assert status(problem)["remaining"] == 2
        assert status(problem)["submissions_to_next_refill"] is None
        assert take(problem, 3) == [True, True, False]

    def test_the_promised_number_of_submissions_is_enough(self):
        """Probes made without a limit count when the author picks this mode."""
        take(rules("explore"), 8)
        problem = rules("cooldown", cooldown_attempts=2)
        ProbeService.record_submission(problem.id, USER)
        promised = status(problem)["submissions_to_next_refill"]
        assert promised == 5
        for _ in range(promised - 1):
            ProbeService.record_submission(problem.id, USER)
        assert status(problem)["can_probe"] is False
        ProbeService.record_submission(problem.id, USER)
        assert status(problem)["can_probe"] is True


class TestConcurrentProbes:
    @pytest.mark.parametrize("mode", ["timed", "cooldown"])
    def test_do_not_overspend(self, mode):
        problem = rules(mode)
        with patch.object(ProbeService, "_now_ms", return_value=1_000):
            with ThreadPoolExecutor(max_workers=16) as pool:
                taken = list(
                    pool.map(
                        lambda _: ProbeService._take_probe(problem, USER), range(40)
                    )
                )
            assert sum(taken) == CAP
            assert status(problem)["remaining"] == 0
            assert status(problem)["used"] == CAP


class TestNoLockout:
    def test_unlimited_never_runs_out(self):
        problem = rules("explore")
        assert all(take(problem, 50))
        assert status(problem)["can_probe"] is True

    @pytest.mark.parametrize("mode", ["block", "written-by-a-newer-release"])
    def test_a_stored_mode_we_do_not_know_is_unlimited(self, mode):
        problem = rules(mode)
        assert all(take(problem, CAP + 5))
        assert status(problem)["mode"] == "explore"

    @pytest.mark.parametrize("mode", ["explore", "timed", "cooldown"])
    def test_redis_down_allows_the_probe(self, mode):
        with patch(
            "purplex.problems_app.services.probe_service.get_rate_limit_client",
            side_effect=redis.ConnectionError("down"),
        ):
            assert take(rules(mode), CAP + 1) == [True] * (CAP + 1)
            assert status(rules(mode))["can_probe"] is True


class TestSettingsValidation:
    @both_factories
    @pytest.mark.parametrize("seconds, valid", [(9, 0), (10, 1), (1800, 1), (1801, 0)])
    def test_refill_bounds_on_the_model(self, factory, seconds, valid):
        problem = factory(probe_mode="timed", refill_seconds=seconds)
        if valid:
            problem.full_clean()
        else:
            with pytest.raises(ValidationError, match="between 10 and 1800"):
                problem.full_clean()

    @both_serializers
    @pytest.mark.parametrize(
        "changes, field, message",
        [
            (
                {"probe_mode": "timed", "refill_seconds": 9},
                "refill_seconds",
                "Must be between 10 and 1800 seconds",
            ),
            (
                {"probe_mode": "timed", "refill_seconds": 1801},
                "refill_seconds",
                "Must be between 10 and 1800 seconds",
            ),
            (
                {"probe_mode": "timed", "max_probes": 0},
                "max_probes",
                "Must be at least 1",
            ),
            (
                {"probe_mode": "cooldown", "cooldown_attempts": 0},
                "cooldown_attempts",
                "Must be at least 1",
            ),
            (
                {"probe_mode": "cooldown", "cooldown_refill": 0},
                "cooldown_refill",
                "Must be at least 1",
            ),
        ],
    )
    def test_saving_says_what_is_wrong(
        self, serializer_class, factory, changes, field, message
    ):
        serializer = serializer_class(factory(), data=changes, partial=True)
        assert not serializer.is_valid()
        assert [str(e) for e in serializer.errors[field]] == [message]
        assert set(serializer.errors) == {field}

    @both_serializers
    def test_a_partial_update_is_checked_as_it_will_be_saved(
        self, serializer_class, factory
    ):
        problem = factory(probe_mode="explore", refill_seconds=5)
        serializer = serializer_class(
            problem, data={"probe_mode": "timed"}, partial=True
        )
        assert not serializer.is_valid()
        assert "refill_seconds" in serializer.errors

    @both_serializers
    def test_settings_of_other_modes_are_not_checked(self, serializer_class, factory):
        serializer = serializer_class(
            factory(),
            data={"probe_mode": "explore", "refill_seconds": 0, "max_probes": 0},
            partial=True,
        )
        assert serializer.is_valid(), serializer.errors

    @both_serializers
    def test_block_from_an_old_client_is_read_as_unlimited(
        self, serializer_class, factory
    ):
        problem = factory(probe_mode="cooldown")
        serializer = serializer_class(
            problem, data={"probe_mode": "block", "max_probes": 4}, partial=True
        )
        assert serializer.is_valid(), serializer.errors
        serializer.save()
        problem.refresh_from_db()
        assert (problem.probe_mode, problem.max_probes) == ("explore", 4)

    @both_serializers
    def test_an_unknown_mode_is_refused(self, serializer_class, factory):
        serializer = serializer_class(
            factory(), data={"probe_mode": "sometimes"}, partial=True
        )
        assert not serializer.is_valid()
        assert "probe_mode" in serializer.errors

    def test_the_service_checks_a_new_problem(self):
        """Authoring without a serializer (an external tool) has the same rules."""
        attrs = {"probe_mode": "timed", "refill_seconds": 5}
        assert AdminProblemService.validate_probe_settings(attrs) == {
            "refill_seconds": "Must be between 10 and 1800 seconds"
        }
        assert (
            AdminProblemService.validate_probe_settings({"probe_mode": "timed"}) == {}
        )

    def test_block_is_not_a_choice(self):
        assert [mode for mode, _ in probe_modes.PROBE_MODE_CHOICES] == [
            "explore",
            "timed",
            "cooldown",
        ]


class TestSnapshot:
    @pytest.mark.parametrize(
        "mode, settings",
        [
            ("explore", {}),
            ("timed", {"max_probes": CAP, "refill_seconds": REFILL}),
            (
                "cooldown",
                {"max_probes": CAP, "cooldown_attempts": 1, "cooldown_refill": 2},
            ),
        ],
    )
    def test_holds_only_what_the_mode_uses(self, mode, settings):
        assert probe_modes.probe_rules_snapshot(rules(mode)) == {
            "probe_mode": mode,
            "probe_first_reminder": False,
            **settings,
        }


class TestBlockMigration:
    """0039 moves the removed mode to ``explore`` and touches nothing else."""

    migration = importlib.import_module(
        "purplex.problems_app.migrations.0039_block_probe_mode_to_explore"
    )

    @both_factories
    def test_block_becomes_explore(self, factory):
        problems = {
            mode: factory(probe_mode=mode, max_probes=4)
            for mode in ("block", "explore", "timed", "cooldown")
        }
        self.migration.block_to_explore(apps, None)
        for problem in problems.values():
            problem.refresh_from_db()
        assert {mode: p.probe_mode for mode, p in problems.items()} == {
            "block": "explore",
            "explore": "explore",
            "timed": "timed",
            "cooldown": "cooldown",
        }
        assert problems["block"].max_probes == 4

    def test_reverse_is_a_no_op(self):
        [operation] = self.migration.Migration.operations
        assert operation.reversible
        problem = ProbeableCodeProblemFactory(probe_mode="explore")
        operation.reverse_code(apps, None)
        problem.refresh_from_db()
        assert problem.probe_mode == "explore"
