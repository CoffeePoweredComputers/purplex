"""
Research export honours RESEARCH_USE consent; demo accounts are kept out of
research exports, admin submission lists and instructor analytics, and are
purged after DEMO_RETENTION_DAYS.
"""

import importlib
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import override_settings
from django.utils import timezone

from purplex.celery_simple import app
from purplex.problems_app.models import UserProgress
from purplex.problems_app.repositories import ProgressRepository
from purplex.problems_app.repositories.course_enrollment_repository import (
    CourseEnrollmentRepository,
)
from purplex.problems_app.services.research_export_service import (
    ResearchExportService,
)
from purplex.problems_app.tasks.cleanup import purge_demo_users
from purplex.submissions.models import HintActivation, Submission, TestExecution
from purplex.submissions.repositories import SubmissionRepository
from purplex.users_app.models import AccountKind, ConsentType, UserProfile
from purplex.users_app.repositories import ConsentRepository
from purplex.users_app.services.data_deletion_service import DataDeletionService
from purplex.users_app.services.data_export_service import DataExportService
from tests.factories import (
    ActivityEventFactory,
    CourseEnrollmentFactory,
    CourseFactory,
    HintActivationFactory,
    ProgressSnapshotFactory,
    SubmissionFactory,
    TestExecutionFactory,
    UserConsentFactory,
    UserFactory,
    UserProfileFactory,
    UserProgressFactory,
)

pytestmark = [pytest.mark.unit, pytest.mark.django_db]

EXPORT_SECTIONS = [
    "submissions",
    "progress",
    "progress_history",
    "hint_usage",
    "activity_events",
]


def _research(user, granted, at):
    return UserConsentFactory(
        user=user,
        consent_type=ConsentType.RESEARCH_USE,
        granted=granted,
        withdrawn_at=None if granted else at,
        granted_at=at,
    )


def _give_data(user):
    """One row of every kind the research export reads."""
    submission = SubmissionFactory(user=user)
    HintActivationFactory(submission=submission)
    UserProgressFactory(user=user)
    ProgressSnapshotFactory(user=user)
    ActivityEventFactory(user=user)


def _exported_usernames(section):
    dataset = ResearchExportService.export_complete_dataset(anonymize=False)
    return {row["user_id"] for row in dataset[section]}


# ─────────────────────────────────────────────────────────────────────────────
# account_kind
# ─────────────────────────────────────────────────────────────────────────────


class TestAccountKind:
    def test_default_is_firebase(self):
        assert UserProfileFactory().account_kind == AccountKind.FIREBASE

    def test_demo_trait(self):
        profile = UserProfileFactory(demo=True)
        assert profile.account_kind == AccountKind.DEMO
        assert profile.firebase_uid.startswith("demo:")

    def test_database_default_for_inserts_without_the_column(self):
        """Code from before the column existed can still insert profiles."""
        user = UserFactory()
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO users_app_userprofile "
                "(user_id, firebase_uid, role, language_preference, "
                "directory_info_visible) VALUES (%s, %s, 'user', 'en', true)",
                [user.id, f"old-code-{user.id}"],
            )
        assert UserProfile.objects.get(user=user).account_kind == "firebase"

    def test_migration_restores_demo_accounts_after_a_rollback(self):
        """Unapplying 0007 drops the column; re-applying it must not turn
        demo visitors into "firebase" accounts (exported, never purged)."""
        from django.apps import apps

        migration = importlib.import_module(
            "purplex.users_app.migrations.0007_userprofile_account_kind"
        )
        # The state right after re-adding the column: everyone "firebase".
        demo = UserProfileFactory(
            firebase_uid="demo:0b7c", account_kind=AccountKind.FIREBASE
        )
        normal = UserProfileFactory(firebase_uid="firebase-demo:lookalike")

        migration.mark_demo_profiles(apps, None)

        demo.refresh_from_db()
        normal.refresh_from_db()
        assert demo.account_kind == AccountKind.DEMO
        assert normal.account_kind == AccountKind.FIREBASE


# ─────────────────────────────────────────────────────────────────────────────
# Research consent
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("section", EXPORT_SECTIONS)
class TestResearchExportConsent:
    def test_granted_is_exported(self, section):
        user = UserFactory()
        _research(user, True, timezone.now())
        _give_data(user)

        assert _exported_usernames(section) == {user.username}

    def test_never_given_is_not_exported(self, section):
        user = UserFactory()
        # Other consents do not count.
        UserConsentFactory(user=user, consent_type=ConsentType.AI_PROCESSING)
        _give_data(user)

        assert _exported_usernames(section) == set()

    def test_withdrawn_is_not_exported(self, section):
        user = UserFactory()
        now = timezone.now()
        _research(user, True, now - timedelta(days=2))
        _research(user, False, now - timedelta(days=1))
        _give_data(user)

        assert _exported_usernames(section) == set()

    def test_regranted_is_exported(self, section):
        user = UserFactory()
        now = timezone.now()
        _research(user, True, now - timedelta(days=3))
        _research(user, False, now - timedelta(days=2))
        _research(user, True, now - timedelta(days=1))
        _give_data(user)

        assert _exported_usernames(section) == {user.username}

    def test_demo_never_exported_even_with_consent(self, section):
        demo = UserProfileFactory(demo=True).user
        _research(demo, True, timezone.now())
        _give_data(demo)
        firebase = UserProfileFactory().user
        _research(firebase, True, timezone.now())
        _give_data(firebase)

        assert _exported_usernames(section) == {firebase.username}

    def test_only_consenting_users_among_many(self, section):
        consenting = [UserFactory(research_consent=True) for _ in range(3)]
        for user in consenting + [UserFactory() for _ in range(2)]:
            _give_data(user)

        assert _exported_usernames(section) == {u.username for u in consenting}


class TestConsentRepository:
    def test_same_timestamp_newest_record_wins(self):
        user = UserFactory()
        at = timezone.now()
        _research(user, True, at)
        _research(user, False, at)

        assert list(ConsentRepository.research_exportable_user_ids()) == []

    def test_matches_consent_service(self):
        """Set-based rule agrees with ConsentService.has_active_consent."""
        from purplex.users_app.services.consent_service import ConsentService

        now = timezone.now()
        users = [UserFactory() for _ in range(4)]
        _research(users[1], True, now)
        _research(users[2], True, now - timedelta(hours=1))
        _research(users[2], False, now)
        _research(users[3], False, now - timedelta(hours=1))
        _research(users[3], True, now)

        ids = {
            row["user_id"] for row in ConsentRepository.research_exportable_user_ids()
        }
        for user in users:
            expected = ConsentService.has_active_consent(user, ConsentType.RESEARCH_USE)
            assert (user.id in ids) is expected


def test_progress_history_base_queryset_honours_consent():
    """The admin progress-history CSV reads this queryset."""
    consenting = UserFactory(research_consent=True)
    ProgressSnapshotFactory(user=consenting)
    ProgressSnapshotFactory(user=UserFactory())
    demo = UserProfileFactory(demo=True).user
    _research(demo, True, timezone.now())
    ProgressSnapshotFactory(user=demo)

    rows = ProgressRepository.get_snapshots_base_queryset()

    assert [s.user_id for s in rows] == [consenting.id]


def test_user_data_export_ignores_research_consent():
    """A user's own GDPR export is complete without research consent."""
    user = UserFactory()
    UserProfileFactory(user=user)
    # No UserProgress row: DataExportService._export_progress reads fields
    # UserProgress does not have (p.score), a separate existing bug.
    submission = SubmissionFactory(user=user)
    HintActivationFactory(submission=submission)
    ActivityEventFactory(user=user)

    data = DataExportService.export_user_data(user)

    assert len(data["submissions"]) == 1
    assert len(data["hint_activations"]) == 1
    assert len(data["activity_events"]) == 1


# ─────────────────────────────────────────────────────────────────────────────
# Admin lists and instructor analytics
# ─────────────────────────────────────────────────────────────────────────────


class TestDemoExcludedFromAdminLists:
    def test_paginated_list_excludes_demo_by_default(self):
        kept = SubmissionFactory(user=UserProfileFactory().user)
        no_profile = SubmissionFactory()
        SubmissionFactory(user=UserProfileFactory(demo=True).user)

        page = SubmissionRepository.get_paginated_submissions()

        assert {s.id for s in page["submissions"]} == {kept.id, no_profile.id}
        assert page["total_count"] == 2

    def test_paginated_list_keeps_rows_of_deleted_users(self):
        orphan = SubmissionFactory()
        orphan.user.delete()

        page = SubmissionRepository.get_paginated_submissions()

        assert [s.id for s in page["submissions"]] == [orphan.id]

    def test_paginated_list_can_include_demo(self):
        SubmissionFactory(user=UserProfileFactory(demo=True).user)

        page = SubmissionRepository.get_paginated_submissions(include_demo=True)

        assert page["total_count"] == 1

    def test_export_excludes_demo_by_default(self):
        kept = SubmissionFactory(user=UserProfileFactory().user)
        demo = SubmissionFactory(user=UserProfileFactory(demo=True).user)

        assert [s.id for s in SubmissionRepository.export_submissions({})] == [kept.id]
        assert {s.id for s in SubmissionRepository.export_submissions({}, True)} == {
            kept.id,
            demo.id,
        }


class TestDemoExcludedFromInstructorAnalytics:
    def test_active_student_ids_skip_demo(self):
        course = CourseFactory()
        student = CourseEnrollmentFactory(course=course).user
        UserProfileFactory(user=student)
        demo = UserProfileFactory(demo=True).user
        CourseEnrollmentFactory(course=course, user=demo)

        assert CourseEnrollmentRepository.get_active_student_ids(course) == [student.id]
        enrollments = CourseEnrollmentRepository.get_enrollments_with_progress_stats(
            course
        )
        assert [e.user_id for e in enrollments] == [student.id]

    def test_error_stats_skip_demo(self):
        course = CourseFactory()
        demo = UserProfileFactory(demo=True).user
        submission = SubmissionFactory(user=demo, course=course)
        TestExecutionFactory(submission=submission, passed=False, error_type="X")

        stats = SubmissionRepository.get_error_stats_for_problem(
            course, submission.problem
        )

        assert stats == []


# ─────────────────────────────────────────────────────────────────────────────
# Purge
# ─────────────────────────────────────────────────────────────────────────────


def _demo_user(age_days):
    user = UserFactory(date_joined=timezone.now() - timedelta(days=age_days))
    UserProfileFactory(user=user, demo=True)
    return user


def _with_rows(user):
    submission = SubmissionFactory(user=user)
    TestExecutionFactory(submission=submission)
    HintActivationFactory(submission=submission)
    UserProgressFactory(user=user)
    ProgressSnapshotFactory(user=user)
    UserConsentFactory(user=user, consent_type=ConsentType.AI_PROCESSING)
    ActivityEventFactory(user=user)
    return submission


class TestPurgeDemoUsers:
    @patch("purplex.users_app.utils.firebase.get_firebase_service")
    def test_purges_only_old_demo_users_and_their_rows(self, firebase):
        old_demo = _demo_user(31)
        old_submission = _with_rows(old_demo)
        young_demo = _demo_user(5)
        _with_rows(young_demo)
        old_firebase = UserFactory(date_joined=timezone.now() - timedelta(days=400))
        UserProfileFactory(user=old_firebase)
        _with_rows(old_firebase)

        with override_settings(DEMO_RETENTION_DAYS=30):
            result = purge_demo_users()

        assert result == {"purged": 1, "errors": 0, "retention_days": 30}
        firebase.assert_not_called()
        assert not User.objects.filter(id=old_demo.id).exists()
        assert not UserProfile.objects.filter(user_id=old_demo.id).exists()
        assert not Submission.objects.filter(id=old_submission.id).exists()
        assert not TestExecution.objects.filter(submission_id=old_submission.id)
        assert not HintActivation.objects.filter(submission_id=old_submission.id)
        assert not Submission.objects.filter(user__isnull=True).exists()
        assert not UserProgress.objects.filter(user__isnull=True).exists()
        for kept in (young_demo, old_firebase):
            assert Submission.objects.filter(user=kept).count() == 1
            assert UserProgress.objects.filter(user=kept).count() == 1

    def test_refuses_non_demo_account(self):
        user = UserProfileFactory().user
        SubmissionFactory(user=user)

        with pytest.raises(ValueError):
            DataDeletionService.purge_demo_user(user.id)

        assert Submission.objects.filter(user=user).count() == 1

    def test_missing_user_is_reported(self):
        assert DataDeletionService.purge_demo_user(10**9)["status"] == "not_found"

    def test_retention_setting_is_honoured(self):
        user = _demo_user(10)

        with override_settings(DEMO_RETENTION_DAYS=7):
            assert purge_demo_users()["purged"] == 1

        assert not User.objects.filter(id=user.id).exists()

    def test_registered_daily_in_beat(self):
        entries = {
            spec["task"]: spec["schedule"] for spec in app.conf.beat_schedule.values()
        }
        assert entries["cleanup.purge_demo_users"] == 86400.0
