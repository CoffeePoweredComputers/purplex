"""The course page's endpoints, which admins and instructors share.

The page builds the same URLs under /api/admin/ and /api/instructor/
(contentService.ts), so every test here runs for both roles.
"""

import pytest
from rest_framework import status

from purplex.problems_app.models import CourseProblemSet
from tests.factories import (
    CourseEnrollmentFactory,
    CourseProblemSetFactory,
    EiplProblemFactory,
    McqProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    UserFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


@pytest.fixture(params=["admin", "instructor"])
def role(request):
    return request.param


@pytest.fixture
def client(request, role):
    return request.getfixturevalue(f"{role}_client")


@pytest.fixture
def url(role, course):
    return f"/api/{role}/courses/{course.course_id}/problem-sets/"


@pytest.fixture
def tied(course):
    """Three sets with order 0, as instructors' sets all had before the fix."""
    return [CourseProblemSetFactory(course=course, order=0) for _ in range(3)]


def listed(client, url):
    return [item["id"] for item in client.get(url).data]


class TestReorder:
    def test_order_persists(self, client, url, course, tied):
        a, b, c = (cps.id for cps in tied)
        assert listed(client, url) == [a, b, c]
        for order in ([a, c, b], [c, a, b]):
            resp = client.put(f"{url}reorder/", {"order": order}, format="json")
            assert resp.status_code == status.HTTP_200_OK
            assert listed(client, url) == order
        assert [item["order"] for item in client.get(url).data] == [0, 1, 2]

    def test_students_see_the_new_order(self, client, url, course, tied):
        a, b, c = tied
        client.put(f"{url}reorder/", {"order": [c.id, a.id, b.id]}, format="json")
        student = UserFactory()
        CourseEnrollmentFactory(user=student, course=course)
        client.force_authenticate(user=student)
        expected = [cps.problem_set.slug for cps in (c, a, b)]

        (enrolled,) = client.get("/api/courses/enrolled/").data
        detail = client.get(f"/api/courses/{course.course_id}/").data
        for items in (enrolled["course"]["problem_sets"], detail["problem_sets"]):
            assert [item["problem_set"]["slug"] for item in items] == expected

    def test_must_list_every_set_once(self, client, url, tied):
        a, b, c = (cps.id for cps in tied)
        foreign = CourseProblemSetFactory(order=7)
        for order in ([a, b], [a, b, b], [c, b, a, foreign.id], [c, b, "x"], None):
            resp = client.put(f"{url}reorder/", {"order": order}, format="json")
            assert resp.status_code == status.HTTP_400_BAD_REQUEST
        assert listed(client, url) == [a, b, c]
        foreign.refresh_from_db()
        assert foreign.order == 7

    def test_patching_one_order(self, client, url, tied):
        a, b, c = (cps.id for cps in tied)
        resp = client.patch(f"{url}{a}/", {"order": 1}, format="json")
        assert resp.status_code == status.HTTP_200_OK
        assert listed(client, url) == [b, c, a]


class TestAddUpdateRemove:
    def _add(self, client, url, problem_set):
        return client.post(
            f"{url}manage/",
            {"problem_set_slug": problem_set.slug, "is_required": False},
            format="json",
        )

    def test_added_sets_go_last(self, client, url, tied):
        added = [self._add(client, url, ProblemSetFactory()) for _ in range(2)]
        assert [resp.status_code for resp in added] == [status.HTTP_201_CREATED] * 2
        assert [resp.data["order"] for resp in added] == [1, 2]
        items = client.get(url).data
        assert [item["id"] for item in items[:3]] == [cps.id for cps in tied]
        assert items[3:] == [resp.data for resp in added]

    def test_first_set_gets_order_0(self, client, url):
        assert self._add(client, url, ProblemSetFactory()).data["order"] == 0

    def test_adding_twice_keeps_one(self, client, url, tied):
        resp = self._add(client, url, tied[0].problem_set)
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["id"] == tied[0].id
        assert len(client.get(url).data) == 3

    def test_remove_by_id(self, client, url, tied):
        a, b, c = (cps.id for cps in tied)
        resp = client.delete(f"{url}{b}/")
        assert resp.status_code == status.HTTP_204_NO_CONTENT
        assert listed(client, url) == [a, c]
        assert client.delete(f"{url}{b}/").status_code == status.HTTP_404_NOT_FOUND

    def test_other_courses_sets_are_out_of_reach(self, client, url):
        foreign = CourseProblemSetFactory()
        for resp in (
            client.delete(f"{url}{foreign.id}/"),
            client.patch(f"{url}{foreign.id}/", {"order": 3}, format="json"),
        ):
            assert resp.status_code == status.HTTP_404_NOT_FOUND
        assert CourseProblemSet.objects.filter(id=foreign.id).exists()

    def test_update_settings(self, client, url, tied):
        item = f"{url}{tied[0].id}/"
        due = "2050-04-02T15:00:00+00:00"
        data = {
            "is_required": False,
            "due_date": "2050-04-02T15:00:00.000Z",
            "deadline_type": "soft",
        }
        assert client.patch(item, data, format="json").status_code == 200
        saved = client.get(url).data[0]
        assert (saved["is_required"], saved["due_date"], saved["deadline_type"]) == (
            False,
            due,
            "soft",
        )
        client.patch(item, {"due_date": None}, format="json")
        assert client.get(url).data[0]["due_date"] is None

    @pytest.mark.parametrize(
        "data", [{"order": -1}, {"deadline_type": "never"}, {"due_date": "soon"}]
    )
    def test_invalid_settings(self, client, url, tied, data):
        resp = client.patch(f"{url}{tied[0].id}/", data, format="json")
        assert resp.status_code == status.HTTP_400_BAD_REQUEST


class TestPermissions:
    @pytest.mark.parametrize("prefix", ["admin", "instructor"])
    def test_student_is_refused(self, authenticated_client, course, tied, prefix):
        self._assert_refused(authenticated_client, prefix, course, tied)

    def test_ta_can_list_but_not_change(self, ta_client, course_with_team):
        tied = [CourseProblemSetFactory(course=course_with_team, order=0)]
        url = f"/api/instructor/courses/{course_with_team.course_id}/problem-sets/"
        assert listed(ta_client, url) == [tied[0].id]
        self._assert_refused(ta_client, "instructor", course_with_team, tied)

    def test_instructor_is_refused_on_admin_routes(
        self, instructor_client, course, tied
    ):
        self._assert_refused(instructor_client, "admin", course, tied)

    def _assert_refused(self, client, prefix, course, tied):
        url = f"/api/{prefix}/courses/{course.course_id}/problem-sets/"
        slug = ProblemSetFactory().slug
        ids = [cps.id for cps in reversed(tied)]
        for resp in (
            client.post(f"{url}manage/", {"problem_set_slug": slug}, format="json"),
            client.put(f"{url}reorder/", {"order": ids}, format="json"),
            client.patch(f"{url}{ids[0]}/", {"order": 9}, format="json"),
            client.delete(f"{url}{ids[0]}/"),
        ):
            assert resp.status_code == status.HTTP_403_FORBIDDEN
        rows = CourseProblemSet.objects.filter(course=course)
        assert set(rows.values_list("id", "order")) == {(i, 0) for i in ids}


class TestListedProblems:
    @pytest.fixture
    def mixed(self, course, instructor):
        """Someone else's set, with one problem of the instructor's."""
        ps = ProblemSetFactory(created_by=UserFactory())
        problems = [
            McqProblemFactory(created_by=ps.created_by),
            EiplProblemFactory(created_by=instructor),
            EiplProblemFactory(created_by=None, is_active=False),
        ]
        for order, problem in enumerate(problems):
            ProblemSetMembershipFactory(problem_set=ps, problem=problem, order=order)
        CourseProblemSetFactory(course=course, problem_set=ps)
        return ps, problems

    def test_lists_others_sets_with_what_can_be_edited(self, client, role, url, mixed):
        _, problems = mixed
        (item,) = client.get(url).data
        assert item["problem_set"]["problems_count"] == 3
        can_edit = {"admin": [True] * 3, "instructor": [False, True, False]}[role]
        assert item["problem_set"]["problems"] == [
            {
                "slug": problem.slug,
                "title": problem.title,
                "is_active": problem.is_active,
                "can_edit": editable,
            }
            for problem, editable in zip(problems, can_edit, strict=True)
        ]

    def test_can_edit_matches_the_editor(self, client, role, url, mixed):
        (item,) = client.get(url).data
        for problem in item["problem_set"]["problems"]:
            resp = client.get(f"/api/{role}/problems/{problem['slug']}/")
            assert (resp.status_code == status.HTTP_200_OK) is problem["can_edit"]

    def test_others_sets_stay_read_only(self, instructor_client, mixed):
        ps, _ = mixed
        detail = f"/api/instructor/problem-sets/{ps.slug}/"
        for resp in (
            instructor_client.put(detail, {"title": "Mine now"}, format="json"),
            instructor_client.delete(detail),
        ):
            assert resp.status_code == status.HTTP_404_NOT_FOUND
        title = ps.title
        ps.refresh_from_db()
        assert ps.title == title

    def test_queries_do_not_grow_with_sets(
        self, client, url, course, mixed, django_assert_num_queries
    ):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as before:
            client.get(url)
        for _ in range(2):
            ps = ProblemSetFactory()
            ProblemSetMembershipFactory(problem_set=ps)
            CourseProblemSetFactory(course=course, problem_set=ps)
        with django_assert_num_queries(len(before)):
            client.get(url)
