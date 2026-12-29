"""An instructor gets the address of a problem for their course site.

GET /api/instructor/lti-registrations/ and
POST /api/instructor/problem-sets/<slug>/problems/<problem_slug>/lti-embed/.
"""

import threading

import pytest
from django.db import connection
from rest_framework.test import APIClient

from purplex.embed.models import Embed, EmbedMode
from tests.factories import (
    CourseFactory,
    CourseInstructorFactory,
    CourseProblemSetFactory,
    LtiEmbedFactory,
    LtiRegistrationFactory,
    McqProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
)
from tests.lti_platform import TOOL_URL

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

SITES_URL = "/api/instructor/lti-registrations/"


def embed_url(problem_set, problem) -> str:
    return (
        f"/api/instructor/problem-sets/{problem_set.slug}"
        f"/problems/{problem.slug}/lti-embed/"
    )


@pytest.fixture
def membership(instructor):
    """A problem in a set the instructor owns."""
    return ProblemSetMembershipFactory(
        problem_set=ProblemSetFactory(created_by=instructor),
        problem=McqProblemFactory(created_by=instructor),
    )


@pytest.fixture
def url(membership):
    return embed_url(membership.problem_set, membership.problem)


def test_the_owner_gets_an_address(
    lti_platform, instructor_client, instructor, membership, url
):
    response = instructor_client.post(url)

    assert response.status_code == 201
    embed = Embed.objects.get()
    assert response.data == {"address": f"{TOOL_URL}/embed/{embed.public_id}/"}
    assert (embed.mode, embed.active) == (EmbedMode.LTI, True)
    assert embed.problem_id == membership.problem_id
    assert embed.problem_set_id == membership.problem_set_id
    assert embed.lti_registration == lti_platform.registration
    assert embed.created_by == instructor


def test_the_address_opens_the_problem(lti_platform, instructor_client, url):
    instructor_client.post(url)
    _, token = lti_platform.visitor(Embed.objects.get())
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Embed {token}")
    assert client.get("/api/embed/problem/").status_code == 200


def test_asking_again_gives_the_same_address(lti_platform, instructor_client, url):
    first = instructor_client.post(url)
    second = instructor_client.post(url)
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.data == first.data
    assert Embed.objects.count() == 1


def test_an_embed_the_administrator_made_is_used(
    lti_platform, instructor_client, membership, url
):
    same_problem = {"problem": membership.problem, "problem_set": None}
    # The factory adds the membership itself, which is there already.
    embeds = [
        LtiEmbedFactory(
            **same_problem, lti_registration=lti_platform.registration, active=active
        )
        for active in (False, True, True)
    ]
    Embed.objects.update(problem_set=membership.problem_set)
    response = instructor_client.post(url)
    assert response.status_code == 200
    assert embeds[1].public_id in response.data["address"]


def test_one_that_was_switched_off_stays_off(lti_platform, instructor_client, url):
    instructor_client.post(url)
    Embed.objects.update(active=False)

    response = instructor_client.post(url)

    assert response.status_code == 409
    assert response.data["code"] == "embed_inactive"
    assert "address" not in response.data
    assert Embed.objects.get().active is False


@pytest.mark.parametrize("asked_before", [False, True])
def test_an_inactive_problem_gets_no_address(
    lti_platform, instructor_client, membership, url, asked_before
):
    """Its embed would not open for students."""
    if asked_before:
        assert instructor_client.post(url).status_code == 201
    membership.problem.is_active = False
    membership.problem.save()

    response = instructor_client.post(url)

    assert response.status_code == 409
    assert response.data["code"] == "problem_inactive"
    assert "address" not in response.data
    assert Embed.objects.count() == int(asked_before)

    membership.problem.is_active = True
    membership.problem.save()
    assert instructor_client.post(url).status_code == (200 if asked_before else 201)


def test_an_inactive_problem_of_another_set_is_not_in_this_one(
    lti_platform, instructor_client, membership
):
    elsewhere = McqProblemFactory(is_active=False)
    response = instructor_client.post(embed_url(membership.problem_set, elsewhere))
    assert response.status_code == 404
    assert response.data["error"] == "This problem is not in the problem set."


# ─── Who may ask ───────────────────────────────────────────────────


@pytest.mark.parametrize("role", ["other instructor", "teaching assistant", "admin"])
def test_only_the_owner_of_the_set(
    lti_platform, api_client, instructor, ta_user, admin_user, membership, url, role
):
    course = CourseFactory()
    CourseProblemSetFactory(course=course, problem_set=membership.problem_set)
    CourseInstructorFactory(course=course, user=instructor, role="primary")
    if role == "teaching assistant":
        CourseInstructorFactory(course=course, user=ta_user, role="ta")
    api_client.force_authenticate(user=admin_user if role == "admin" else ta_user)

    assert api_client.post(url).status_code == 404
    assert not Embed.objects.exists()


def test_not_a_student(lti_platform, authenticated_client, user, url):
    assert authenticated_client.post(url).status_code == 403
    assert authenticated_client.get(SITES_URL).status_code == 403
    assert not Embed.objects.exists()


def test_not_without_signing_in(lti_platform, api_client, url):
    assert api_client.post(url).status_code in (401, 403)
    assert api_client.get(SITES_URL).status_code in (401, 403)


# ─── What it takes ─────────────────────────────────────────────────


def test_the_problem_must_be_in_the_set(
    lti_platform, instructor_client, instructor, membership
):
    elsewhere = McqProblemFactory(created_by=instructor)
    response = instructor_client.post(embed_url(membership.problem_set, elsewhere))
    assert response.status_code == 404
    assert response.data["error"] == "This problem is not in the problem set."
    missing = instructor_client.post(
        f"/api/instructor/problem-sets/{membership.problem_set.slug}"
        "/problems/no-such-problem/lti-embed/"
    )
    assert missing.status_code == 404
    assert not Embed.objects.exists()


@pytest.mark.parametrize(
    "off",
    [
        {"LTI_EMBED_ENABLED": False},
        {"DEMO_EMBED_ENABLED": False},
        {"LTI_TOOL_BASE_URL": ""},
        "no registration",
        "inactive registration",
    ],
)
def test_not_while_lti_is_not_available(
    lti_platform, settings, instructor_client, url, off
):
    if off == "no registration":
        lti_platform.deployment.delete()
        lti_platform.registration.delete()
    elif off == "inactive registration":
        lti_platform.registration.active = False
        lti_platform.registration.save()
    else:
        for name, value in off.items():
            setattr(settings, name, value)

    sites = instructor_client.get(SITES_URL)
    assert (sites.status_code, sites.data) == (200, [])
    response = instructor_client.post(url)
    assert response.status_code == 404
    assert response.data["error"] == "No course site is connected to Purplex."
    assert not Embed.objects.exists()


def test_the_course_sites_are_listed_by_name_only(lti_platform, instructor_client):
    LtiRegistrationFactory(name="Switched off", active=False)
    registration = lti_platform.registration
    response = instructor_client.get(SITES_URL)
    assert response.data == [{"id": registration.id, "name": registration.name}]


class TestSeveralCourseSites:
    @pytest.fixture
    def other(self, lti_platform):
        return LtiRegistrationFactory(name="Another Canvas")

    def test_the_request_names_one(self, lti_platform, other, instructor_client, url):
        addresses = set()
        for site in (lti_platform.registration, other):
            response = instructor_client.post(
                url, {"registration": site.id}, format="json"
            )
            assert response.status_code == 201
            embed = Embed.objects.get(lti_registration=site)
            assert embed.public_id in response.data["address"]
            addresses.add(response.data["address"])
        assert len(addresses) == 2

    @pytest.mark.parametrize("registration", [None, 0, "x", [1], {}])
    def test_none_or_an_unknown_one_is_refused(
        self, lti_platform, other, instructor_client, url, registration
    ):
        body = {} if registration is None else {"registration": registration}
        response = instructor_client.post(url, body, format="json")
        assert response.status_code == 400
        assert response.data["code"] == "validation_error"
        assert not Embed.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_two_requests_at_once_make_one_embed(lti_platform, instructor, url):
    start = threading.Barrier(4)
    statuses = []

    def ask():
        try:
            client = APIClient()
            client.force_authenticate(user=instructor)
            start.wait(timeout=10)
            statuses.append(client.post(url).status_code)
        finally:
            connection.close()

    threads = [threading.Thread(target=ask) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert sorted(statuses) == [200, 200, 200, 201]
    assert Embed.objects.count() == 1
