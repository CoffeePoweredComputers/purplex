"""Integration tests for admin submission management API endpoints.

Validates the HTTP contract for admin submission listing (paginated),
submission detail, and category management.
"""

import pytest
from rest_framework import status

from tests.factories import (
    EiplProblemFactory,
    ProblemCategoryFactory,
    ProblemSetFactory,
    SubmissionFactory,
    UserFactory,
    UserProfileFactory,
    UserProgressFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

# ---------------------------------------------------------------------------
# Field sets — from inline dicts in admin_views.py
# ---------------------------------------------------------------------------

# AdminSubmissionListView GET response (admin_views.py:578-654)
ADMIN_SUBMISSIONS_RESPONSE_FIELDS = {
    "results",
    "count",
    "next",
    "previous",
    "total_pages",
    "current_page",
    "filters",
}

# Individual submission item in admin list
ADMIN_SUBMISSION_ITEM_FIELDS = {
    "id",
    "user",
    "problem",
    "problem_slug",
    "problem_set",
    "course",
    "submission_type",
    "programming_language",
    "score",
    "status",
    "comprehension_level",
    "is_correct",
    "execution_status",
    "submitted_at",
    "passed_all_tests",
    "execution_time_ms",
    "memory_used_mb",
}

# ProblemCategorySerializer fields (serializers.py:23-36)
# Note: problems_count requires annotation — may be missing
CATEGORY_FIELDS_MINIMAL = {
    "id",
    "name",
    "slug",
    "description",
    "icon",
    "color",
    "order",
}


# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------
def admin_submissions_url():
    return "/api/admin/submissions/"


def admin_submission_detail_url(submission_id):
    return f"/api/admin/submissions/{submission_id}/"


def admin_categories_url():
    return "/api/admin/categories/"


def admin_category_detail_url(pk):
    return f"/api/admin/categories/{pk}/"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def admin_submission(db):
    """A submission visible to admin."""
    student = UserFactory(username="admin_sub_student")
    UserProfileFactory(user=student)
    problem = EiplProblemFactory(is_active=True)
    ps = ProblemSetFactory()
    return SubmissionFactory(user=student, problem=problem, problem_set=ps)


# ===========================================================================
# TestAdminSubmissionList
# ===========================================================================
class TestAdminSubmissionList:
    """GET /api/admin/submissions/"""

    def test_list_success(self, admin_client, admin_submission):
        resp = admin_client.get(admin_submissions_url())
        assert resp.status_code == status.HTTP_200_OK

    def test_list_response_shape(self, admin_client, admin_submission):
        resp = admin_client.get(admin_submissions_url())
        assert resp.status_code == status.HTTP_200_OK
        assert set(resp.data.keys()) == ADMIN_SUBMISSIONS_RESPONSE_FIELDS

    def test_list_item_shape(self, admin_client, admin_submission):
        resp = admin_client.get(admin_submissions_url())
        assert resp.status_code == status.HTTP_200_OK
        assert len(resp.data["results"]) >= 1
        item = resp.data["results"][0]
        assert set(item.keys()) == ADMIN_SUBMISSION_ITEM_FIELDS

    def test_list_pagination(self, admin_client, admin_submission):
        resp = admin_client.get(admin_submissions_url(), {"page": 1, "page_size": 5})
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["current_page"] == 1

    def test_list_filters_metadata(self, admin_client, admin_submission):
        resp = admin_client.get(admin_submissions_url())
        assert resp.status_code == status.HTTP_200_OK
        filters = resp.data["filters"]
        assert "problem_sets" in filters
        assert "courses" in filters
        assert "statuses" in filters

    def test_list_and_export_leave_out_demo_accounts(
        self, admin_client, admin_submission
    ):
        SubmissionFactory(user=UserProfileFactory(demo=True).user)

        resp = admin_client.get(admin_submissions_url())
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["count"] == 1
        assert [r["user"] for r in resp.data["results"]] == ["admin_sub_student"]

        resp = admin_client.post(
            "/api/admin/submissions/export/", {"format": "json"}, format="json"
        )
        assert resp.status_code == status.HTTP_200_OK
        assert [r["user"] for r in resp.data] == ["admin_sub_student"]

    def test_list_non_admin_forbidden(self, authenticated_client):
        resp = authenticated_client.get(admin_submissions_url())
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_list_instructor_forbidden(self, instructor_client):
        resp = instructor_client.get(admin_submissions_url())
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_list_unauthenticated(self, api_client):
        resp = api_client.get(admin_submissions_url())
        assert resp.status_code in (
            status.HTTP_401_UNAUTHORIZED,
            status.HTTP_403_FORBIDDEN,
        )


# ===========================================================================
# TestAdminSubmissionExport
# ===========================================================================
class TestAdminSubmissionExport:
    """POST /api/admin/submissions/export/ carries each submission's language."""

    @pytest.fixture
    def java_and_python_submissions(self, db):
        ps = ProblemSetFactory()
        java_problem = EiplProblemFactory(java=True, is_active=True)
        java_submission = SubmissionFactory(
            problem=java_problem, problem_set=ps, raw_input="It triples x"
        )
        # Progress for the same context fills the user_* columns.
        UserProgressFactory(
            user=java_submission.user,
            problem=java_problem,
            problem_set=ps,
            course=java_submission.course,
            attempts=3,
        )
        SubmissionFactory(problem=EiplProblemFactory(is_active=True), problem_set=ps)

    def test_json_export_has_programming_language(
        self, admin_client, java_and_python_submissions
    ):
        resp = admin_client.post(
            "/api/admin/submissions/export/", {"format": "json"}, format="json"
        )
        assert resp.status_code == status.HTTP_200_OK, resp.data
        rows = {row["programming_language"]: row for row in resp.data}
        assert sorted(rows) == ["java", "python"]
        assert rows["java"]["user_total_attempts"] == 3
        assert rows["python"]["user_total_attempts"] == 0

    def test_csv_export_has_programming_language(
        self, admin_client, java_and_python_submissions
    ):
        import csv
        import io

        resp = admin_client.post(
            "/api/admin/submissions/export/", {"format": "csv"}, format="json"
        )
        assert resp.status_code == status.HTTP_200_OK
        rows = list(csv.DictReader(io.StringIO(resp.content.decode())))
        assert sorted(row["programming_language"] for row in rows) == [
            "java",
            "python",
        ]


# ===========================================================================
# TestAdminSubmissionDetail
# ===========================================================================
class TestAdminSubmissionDetail:
    """GET /api/admin/submissions/{id}/"""

    def test_detail_success(self, admin_client, admin_submission):
        resp = admin_client.get(
            admin_submission_detail_url(admin_submission.submission_id)
        )
        assert resp.status_code == status.HTTP_200_OK

    def test_detail_nonexistent_404(self, admin_client):
        resp = admin_client.get(
            admin_submission_detail_url("00000000-0000-0000-0000-000000000000")
        )
        assert resp.status_code == status.HTTP_404_NOT_FOUND

    def test_detail_non_admin_forbidden(self, authenticated_client, admin_submission):
        resp = authenticated_client.get(
            admin_submission_detail_url(admin_submission.submission_id)
        )
        assert resp.status_code == status.HTTP_403_FORBIDDEN


# ===========================================================================
# TestAdminCategories
# ===========================================================================
class TestAdminCategories:
    """GET/POST /api/admin/categories/"""

    def test_list_success(self, admin_client):
        ProblemCategoryFactory()
        resp = admin_client.get(admin_categories_url())
        assert resp.status_code == status.HTTP_200_OK
        assert isinstance(resp.data, list)

    def test_create_success(self, admin_client):
        resp = admin_client.post(
            admin_categories_url(),
            {"name": "New Category", "description": "Test category"},
            format="json",
        )
        assert resp.status_code == status.HTTP_201_CREATED
        assert resp.data["name"] == "New Category"

    def test_create_non_admin_forbidden(self, authenticated_client):
        resp = authenticated_client.post(
            admin_categories_url(),
            {"name": "Fail", "description": "nope"},
            format="json",
        )
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_list_unauthenticated(self, api_client):
        resp = api_client.get(admin_categories_url())
        assert resp.status_code in (
            status.HTTP_401_UNAUTHORIZED,
            status.HTTP_403_FORBIDDEN,
        )
