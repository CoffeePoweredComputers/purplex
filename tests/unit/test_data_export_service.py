"""
Tests for DataExportService — GDPR Art. 15/20 (Data Portability).

Covers: profile export, consent history inclusion, age verification,
nominee data, and overall export structure.
"""

from datetime import timedelta

import pytest

from purplex.users_app.models import ConsentType
from purplex.users_app.services.data_export_service import DataExportService
from tests.factories import (
    ActivityEventFactory,
    AgeVerificationFactory,
    CourseEnrollmentFactory,
    CourseFactory,
    DataPrincipalNomineeFactory,
    DebugFixProblemFactory,
    EiplProblemFactory,
    HintActivationFactory,
    ProblemHintFactory,
    SegmentationAnalysisFactory,
    SubmissionFactory,
    UserConsentFactory,
    UserProgressFactory,
)

pytestmark = [pytest.mark.unit, pytest.mark.django_db]


class TestExportUserData:
    """Tests for DataExportService.export_user_data()."""

    def test_export_contains_required_keys(self, user):
        data = DataExportService.export_user_data(user)
        assert data["export_version"] == "1.0"
        assert data["user_id"] == user.id
        assert "profile" in data
        assert "submissions" in data
        assert "progress" in data
        assert "enrollments" in data
        assert "consent_history" in data

    def test_export_profile_contains_user_info(self, user):
        data = DataExportService.export_user_data(user)
        profile = data["profile"]
        assert profile["username"] == user.username
        assert profile["email"] == user.email
        assert "role" in profile
        assert "language_preference" in profile
        assert "directory_info_visible" in profile

    def test_export_includes_consent_history(self, user):
        UserConsentFactory(user=user, consent_type=ConsentType.PRIVACY_POLICY)
        UserConsentFactory(user=user, consent_type=ConsentType.AI_PROCESSING)
        data = DataExportService.export_user_data(user)
        assert len(data["consent_history"]) == 2

    def test_export_includes_age_verification_when_present(self, user):
        AgeVerificationFactory(user=user, is_minor=False, is_child=False)
        data = DataExportService.export_user_data(user)
        assert "age_verification" in data
        assert data["age_verification"]["is_minor"] is False
        assert data["age_verification"]["is_child"] is False

    def test_export_excludes_age_verification_when_absent(self, user):
        data = DataExportService.export_user_data(user)
        assert "age_verification" not in data

    def test_export_includes_nominee_when_present(self, user):
        DataPrincipalNomineeFactory(
            user=user,
            nominee_name="Jane Doe",
            nominee_email="jane@example.com",
            nominee_relationship="parent",
        )
        data = DataExportService.export_user_data(user)
        assert "data_nominee" in data
        assert data["data_nominee"]["nominee_name"] == "Jane Doe"

    def test_export_excludes_nominee_when_absent(self, user):
        data = DataExportService.export_user_data(user)
        assert "data_nominee" not in data

    def test_export_profile_without_profile_object(self):
        """User without a UserProfile should still export basic fields."""
        from django.contrib.auth.models import User

        user = User.objects.create_user(username="barebones", password="test123")
        data = DataExportService.export_user_data(user)
        assert data["profile"]["username"] == "barebones"
        # Should not have role/language since no profile
        assert "role" not in data["profile"]


class TestExportSubmissions:
    """Exported submissions say which language the code is in."""

    def test_submission_carries_programming_language(self, user):
        SubmissionFactory(
            user=user,
            problem=DebugFixProblemFactory(java=True),
            submission_type="debug_fix",
            raw_input="public static int add(int a, int b) { return a + b; }",
        )
        SubmissionFactory(user=user)

        data = DataExportService.export_user_data(user)

        languages = sorted(s["programming_language"] for s in data["submissions"])
        assert languages == ["java", "python"]


class TestExportEveryRecordKind:
    """One row of each kind a user can own goes through the real export."""

    def test_progress_row_is_exported(self, user):
        problem = EiplProblemFactory(title="Double it")
        UserProgressFactory(
            user=user,
            problem=problem,
            attempts=3,
            best_score=80,
            average_score=60.0,
            is_completed=True,
            status="completed",
            hints_used=1,
            total_time_spent=timedelta(minutes=5),
        )

        progress = DataExportService.export_user_data(user)["progress"]

        assert len(progress) == 1
        row = progress[0]
        assert row["problem"] == "Double it"
        assert row["attempts"] == 3
        assert row["best_score"] == 80
        assert row["average_score"] == 60.0
        assert row["is_completed"] is True
        assert row["status"] == "completed"
        assert row["hints_used"] == 1
        assert row["total_time_spent"] == "0:05:00"

    def test_enrollment_row_is_exported(self, user):
        course = CourseFactory(name="Intro to Python")
        CourseEnrollmentFactory(user=user, course=course)

        enrollments = DataExportService.export_user_data(user)["enrollments"]

        assert len(enrollments) == 1
        assert enrollments[0]["course"] == "Intro to Python"
        assert enrollments[0]["course_id"] == course.course_id
        assert enrollments[0]["is_active"] is True

    def test_submission_hint_analysis_and_event_rows_are_exported(self, user):
        problem = EiplProblemFactory(title="Double it")
        submission = SubmissionFactory(user=user, problem=problem)
        HintActivationFactory(
            submission=submission,
            hint=ProblemHintFactory(problem=problem, hint_type="subgoal_highlight"),
        )
        SegmentationAnalysisFactory(submission=submission, segment_count=2)
        ActivityEventFactory(
            user=user, problem=problem, course=CourseFactory(name="Intro")
        )

        data = DataExportService.export_user_data(user)

        assert [s["problem"] for s in data["submissions"]] == ["Double it"]
        assert [h["hint_type"] for h in data["hint_activations"]] == [
            "subgoal_highlight"
        ]
        assert [a["segment_count"] for a in data["ai_analyses"]] == [2]
        assert [(e["problem"], e["course"]) for e in data["activity_events"]] == [
            ("Double it", "Intro")
        ]
