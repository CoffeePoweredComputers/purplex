"""Integration tests for programming language metadata and submission language.

GET /api/programming-languages/ serves the registry; POST /api/submit/ records
the problem's language on the Submission, and review endpoints return it.
"""

import dataclasses

import pytest
from django.urls import reverse
from rest_framework import status

from purplex.problems_app.languages import PYTHON, base
from tests.factories import (
    CourseEnrollmentFactory,
    CourseFactory,
    CourseProblemSetFactory,
    McqProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

LANGUAGES_URL = reverse("programming_languages")
SUBMIT_URL = reverse("submit_activity")

FAKE_JAVA = dataclasses.replace(
    PYTHON,
    key="java",
    label="Java",
    comment_prefix="//",
    ace_mode="java",
    supports_suggested_trace=False,
)


@pytest.fixture
def java_registered(monkeypatch):
    monkeypatch.setitem(base._REGISTRY, "java", FAKE_JAVA)


class TestProgrammingLanguagesEndpoint:
    def test_requires_authentication(self, api_client):
        response = api_client.get(LANGUAGES_URL)

        assert response.status_code in (
            status.HTTP_401_UNAUTHORIZED,
            status.HTTP_403_FORBIDDEN,
        )

    def test_returns_registry_and_problem_types(self, authenticated_client):
        response = authenticated_client.get(LANGUAGES_URL)

        assert response.status_code == status.HTTP_200_OK
        assert response.data["default"] == "python"
        python = response.data["languages"][0]
        assert python["key"] == "python"
        assert python["label"] == "Python"
        assert python["ace_mode"] == "python"
        assert python["comment_prefix"] == "#"
        assert "list[int]" in python["signature_types"]
        assert python["features"] == {"suggested_trace": True}
        assert response.data["problem_types"]["eipl"] == ["python"]
        assert response.data["problem_types"]["refute"] == ["python"]

    def test_registered_language_hidden_until_enabled(
        self, authenticated_client, java_registered
    ):
        response = authenticated_client.get(LANGUAGES_URL)

        keys = [lang["key"] for lang in response.data["languages"]]
        assert keys == ["python"]
        assert response.data["problem_types"]["debug_fix"] == ["python"]

    def test_lists_newly_registered_language(
        self, authenticated_client, java_registered, settings
    ):
        settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java"]
        response = authenticated_client.get(LANGUAGES_URL)

        keys = [lang["key"] for lang in response.data["languages"]]
        assert keys == ["python", "java"]
        java = response.data["languages"][1]
        assert java["comment_prefix"] == "//"
        assert java["features"] == {"suggested_trace": False}

    def test_read_only(self, authenticated_client):
        response = authenticated_client.post(LANGUAGES_URL, {}, format="json")

        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED


class TestSubmissionRecordsLanguage:
    def _submit(self, client, user, problem):
        course = CourseFactory()
        CourseEnrollmentFactory(user=user, course=course)
        problem_set = ProblemSetFactory()
        CourseProblemSetFactory(course=course, problem_set=problem_set)
        ProblemSetMembershipFactory(problem_set=problem_set, problem=problem)
        client.force_authenticate(user=user)
        response = client.post(
            SUBMIT_URL,
            {
                "problem_slug": problem.slug,
                "raw_input": "b",
                "problem_set_slug": problem_set.slug,
                "course_id": course.course_id,
            },
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK, response.data
        return problem.submissions.get()

    def test_python_problem(self, api_client, user):
        submission = self._submit(api_client, user, McqProblemFactory())

        assert submission.programming_language == "python"

    def test_language_copied_from_problem(self, api_client, user, java_registered):
        problem = McqProblemFactory(programming_language="java")

        submission = self._submit(api_client, user, problem)

        assert submission.programming_language == "java"

    def test_history_returns_language(self, api_client, user, java_registered):
        problem = McqProblemFactory(programming_language="java")
        self._submit(api_client, user, problem)

        response = api_client.get(
            reverse("submission_history", kwargs={"problem_slug": problem.slug})
        )

        assert response.status_code == status.HTTP_200_OK
        submissions = response.data["submissions"]
        assert [s["programming_language"] for s in submissions] == ["java"]

    def test_admin_list_and_detail_return_language(
        self, api_client, user, admin_user, java_registered
    ):
        problem = McqProblemFactory(programming_language="java")
        submission = self._submit(api_client, user, problem)
        api_client.force_authenticate(user=admin_user)

        listing = api_client.get(reverse("admin_submission_list"))
        detail = api_client.get(
            reverse(
                "admin_submission_detail",
                kwargs={"submission_id": submission.submission_id},
            )
        )

        assert listing.status_code == status.HTTP_200_OK
        assert [s["programming_language"] for s in listing.data["results"]] == ["java"]
        assert detail.status_code == status.HTTP_200_OK
        assert detail.data["programming_language"] == "java"
