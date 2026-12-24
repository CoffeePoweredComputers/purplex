"""Past results outlive edits to their problem's test cases (#327).

Every value of a hidden test is a sentinel containing ``LEAK``. The results are
stored by the service the pipelines use, the problem is saved through the API
the editor uses, and the responses are the ones students and staff load.
"""

import importlib
import json
import threading
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection, transaction
from django.urls import reverse
from rest_framework.test import APIClient

from purplex.problems_app.models import TestCase
from purplex.problems_app.repositories import ProblemRepository
from purplex.problems_app.services.admin_service import AdminProblemService
from purplex.submissions.models import TestExecution
from purplex.submissions.services import SubmissionService
from tests.factories import (
    CodeVariationFactory,
    CourseEnrollmentFactory,
    CourseFactory,
    CourseInstructorFactory,
    CourseProblemSetFactory,
    DebugFixProblemFactory,
    EiplProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetMembershipFactory,
    PromptProblemFactory,
    SubmissionFactory,
    TestCaseFactory,
    TestExecutionFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

TYPES = {
    "eipl": EiplProblemFactory,
    "prompt": PromptProblemFactory,
    "debug_fix": DebugFixProblemFactory,
    "probeable_code": ProbeableCodeProblemFactory,
    "probeable_spec": ProbeableSpecProblemFactory,
}
all_types = pytest.mark.parametrize("problem_type", TYPES)
SEEN, SECRET = 0, 1  # the tests of a world, by position


def values_of(name, hidden=False):
    return {
        "inputs": [f"{name}-input"],
        "expected_output": f"{name}-expected",
        "description": f"{name}-description",
        "is_hidden": hidden,
        "is_sample": False,
    }


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def make_world():
    """A problem with a visible and a hidden test, and a graded submission."""

    def make(problem_type="debug_fix"):
        author = UserProfileFactory(role="instructor").user
        student = UserProfileFactory(role="user").user
        problem = TYPES[problem_type](
            is_active=True,
            created_by=author,
            function_signature="def f(x: str) -> str",
            function_name="f",
        )
        tests = [
            TestCaseFactory(problem=problem, order=0, **values_of("seen")),
            TestCaseFactory(problem=problem, order=1, **values_of("LEAK", hidden=True)),
        ]
        problem_set = ProblemSetMembershipFactory(
            problem=problem, problem_set__is_public=True
        ).problem_set
        course = CourseFactory()
        CourseProblemSetFactory(course=course, problem_set=problem_set)
        CourseEnrollmentFactory(course=course, user=student)
        CourseInstructorFactory(course=course, user=author, role="primary")
        world = SimpleNamespace(
            problem=problem,
            tests=tests,
            course=course,
            problem_set=problem_set,
            student_user=student,
            student=client_for(student),
            author=client_for(author),
        )
        world.submission = grade(world)
        return world

    return make


def grade(world):
    """Store a graded submission: every test passed."""
    submission = SubmissionFactory(
        user=world.student_user,
        problem=world.problem,
        problem_set=world.problem_set,
        course=world.course,
        submission_type=world.problem.problem_type,
    )
    version = CodeVariationFactory(submission=submission, is_selected=True)
    SubmissionService.record_eipl_test_results(
        submission,
        [
            {
                "variation": version,
                "test_results": [
                    {
                        "test_case_id": test.id,
                        "passed": True,
                        "inputs": test.inputs,
                        "expected": test.expected_output,
                        "actual": test.expected_output,
                    }
                    for test in world.tests
                ],
            }
        ],
    )
    return submission


def load_tests(world):
    response = world.author.get(problem_url(world))
    assert response.status_code == 200
    return json.loads(response.content)["test_cases"]


def problem_url(world):
    return f"/api/instructor/problems/{world.problem.slug}/"


def put(world, test_cases):
    return world.author.put(
        problem_url(world), {"test_cases": test_cases}, format="json"
    )


def save(world, test_cases):
    response = put(world, test_cases)
    assert response.status_code == 200, response.content
    return json.loads(response.content)["test_cases"]


def stored(model):
    return list(model.objects.order_by("pk").values())


def shown_to_student(world):
    """The one attempt in the history; no student response has the sentinel."""
    where = {
        "problem_set_slug": world.problem_set.slug,
        "course_id": world.course.course_id,
    }
    responses = {
        name: world.student.get(reverse(name, args=args), query)
        for name, args, query in [
            ("submission_history", [world.problem.slug], where),
            ("last_submission", [world.problem.slug], where),
            ("problem_detail", [world.problem.slug], {}),
            ("problem_set_detail", [world.problem_set.slug], {}),
            ("data_export", [], {}),
        ]
    }
    for name, response in responses.items():
        assert response.status_code == 200, name
        assert "LEAK" not in response.content.decode(), name
    (attempt,) = responses["submission_history"].json()["submissions"]
    (live,) = responses["last_submission"].json()["results"]
    (version,) = attempt["data"]["variations"]
    assert len(live["test_results"]) == len(version["test_results"])
    assert live["hidden_tests"] == version["hidden_tests"]
    assert (version["tests_passed"], version["total_tests"]) == (2, 2)
    return version


def shown_to_staff(world):
    response = world.author.get(
        reverse(
            "instructor_submission_detail",
            args=[world.course.course_id, str(world.submission.submission_id)],
        )
    )
    assert response.status_code == 200, response.content
    return response.json()["test_results"]


@all_types
class TestSave:
    def test_unchanged_save_changes_no_row(self, make_world, problem_type):
        world = make_world(problem_type)
        tests, results = stored(TestCase), stored(TestExecution)
        assert len(tests) == len(results) == 2

        loaded = load_tests(world)
        assert save(world, loaded) == loaded

        assert stored(TestCase) == tests
        assert stored(TestExecution) == results
        assert len(shown_to_student(world)["test_results"]) == 1

    def test_edited_test_keeps_the_old_result(self, make_world, problem_type):
        world = make_world(problem_type)
        tests = load_tests(world)
        for test in tests:
            test.update(
                inputs=["new-input"],
                expected_output="new-expected",
                description="new-description",
            )
        save(world, tests)

        assert {t.inputs[0] for t in world.problem.test_cases.all()} == {"new-input"}
        version = shown_to_student(world)
        (row,) = version["test_results"]
        assert row["test_case_id"] == world.tests[SEEN].id
        assert (row["inputs"], row["expected"], row["actual"]) == (
            ["seen-input"],
            "seen-expected",
            "seen-expected",
        )
        assert version["hidden_tests"] == {"passed": 1, "total": 1}
        assert [(r["inputs"], r["description"]) for r in shown_to_staff(world)] == [
            (["seen-input"], "seen-description"),
            (["LEAK-input"], "LEAK-description"),
        ]

    def test_deleted_tests_keep_their_results(self, make_world, problem_type):
        world = make_world(problem_type)
        save(world, [values_of("other")])

        assert [t.inputs for t in world.problem.test_cases.all()] == [["other-input"]]
        version = shown_to_student(world)
        (row,) = version["test_results"]
        assert row["test_case_id"] is None
        assert (row["inputs"], row["expected"]) == (["seen-input"], "seen-expected")
        assert version["hidden_tests"] == {"passed": 1, "total": 1}
        staff_rows = shown_to_staff(world)
        assert [
            (r["test_case_id"], r["inputs"], r["description"], r["is_hidden"])
            for r in staff_rows
        ] == [
            (None, ["seen-input"], "seen-description", False),
            (None, ["LEAK-input"], "LEAK-description", True),
        ]

    def test_add_remove_and_reorder(self, make_world, problem_type):
        world = make_world(problem_type)
        seen, secret = load_tests(world)
        saved = save(world, [values_of("first"), secret, seen, values_of("last")])

        assert [t["description"] for t in saved] == [
            "first-description",
            "LEAK-description",
            "seen-description",
            "last-description",
        ]
        assert [t["order"] for t in saved] == [0, 1, 2, 3]
        assert [saved[1]["id"], saved[2]["id"]] == [secret["id"], seen["id"]]
        assert load_tests(world) == saved

    def test_id_of_another_problem_is_rejected(self, make_world, problem_type):
        world = make_world(problem_type)
        foreign = TestCaseFactory(problem=TYPES[problem_type]())
        tests, results = stored(TestCase), stored(TestExecution)

        loaded = load_tests(world)
        response = put(world, [loaded[0], {**loaded[1], "id": foreign.id}])

        assert response.status_code == 400
        (message,) = response.json()["test_cases"]
        assert message.startswith("Test 2: ")
        assert stored(TestCase) == tests
        assert stored(TestExecution) == results

    def test_id_sent_twice_is_rejected(self, make_world, problem_type):
        world = make_world(problem_type)
        seen, _ = load_tests(world)
        response = put(world, [seen, seen])
        assert response.status_code == 400
        assert response.json()["test_cases"] == [
            f"Test 2: test case {seen['id']} is sent twice."
        ]
        assert world.problem.test_cases.count() == 2


class TestSaveDetails:
    def test_fields_left_out_keep_their_value(self, make_world):
        world = make_world()
        (_, secret) = load_tests(world)
        del secret["is_hidden"], secret["description"]
        (saved,) = save(world, [secret])
        assert saved["is_hidden"] is True
        assert saved["description"] == "LEAK-description"

    def test_values_that_compare_equal_are_still_saved(self, make_world):
        """1 == True in Python, but not as a test's value."""
        world = make_world()
        test = world.tests[SEEN]
        test.expected_output = 1
        test.save()
        seen, secret = load_tests(world)
        save(world, [{**seen, "expected_output": True}, secret])
        test.refresh_from_db()
        assert test.expected_output is True

    def test_null_id_is_a_new_test(self, make_world):
        world = make_world()
        seen, secret = load_tests(world)
        saved = save(world, [seen, secret, {**values_of("third"), "id": None}])
        assert [t["id"] for t in saved[:2]] == [seen["id"], secret["id"]]
        assert saved[2]["id"] not in (None, seen["id"], secret["id"])

    def test_problem_loaded_with_its_tests_shows_the_saved_ones(self, make_world):
        slug = make_world().problem.slug
        problem = ProblemRepository.get_problem_with_test_cases(slug)
        assert len(problem.test_cases.all()) == 2
        AdminProblemService.save_test_cases(problem, [values_of("other")])
        assert [t.inputs for t in problem.test_cases.all()] == [["other-input"]]

    def test_new_problem_ignores_ids(self, make_world):
        """A payload copied from another problem makes new tests."""
        world = make_world()
        response = world.author.post(
            "/api/instructor/problems/",
            {
                "problem_type": "probeable_code",
                "title": "A copy",
                "function_name": "f",
                "function_signature": "def f(x: str) -> str",
                "reference_solution": "def f(x):\n    return x",
                "test_cases": load_tests(world),
            },
            format="json",
        )
        assert response.status_code == 201, response.content
        assert world.problem.test_cases.count() == 2
        assert TestCase.objects.count() == 4


class TestHiddenness:
    def hide_seen_test(self, world, hidden):
        seen, secret = load_tests(world)
        save(world, [{**seen, "is_hidden": hidden}, secret])

    def test_test_that_became_hidden(self, make_world):
        world = make_world()
        self.hide_seen_test(world, True)
        version = shown_to_student(world)
        assert version["test_results"] == []
        assert version["hidden_tests"] == {"passed": 2, "total": 2}

    def test_test_that_became_hidden_and_was_then_deleted(self, make_world):
        world = make_world()
        self.hide_seen_test(world, True)
        save(world, [values_of("other")])
        version = shown_to_student(world)
        assert version["test_results"] == []
        assert version["hidden_tests"] == {"passed": 2, "total": 2}

    def test_hidden_test_that_became_visible(self, make_world):
        """The result was made while it was hidden, so it stays hidden."""
        world = make_world()
        seen, secret = load_tests(world)
        save(world, [seen, {**values_of("public"), "id": secret["id"]}])
        version = shown_to_student(world)
        assert len(version["test_results"]) == 1
        assert version["hidden_tests"] == {"passed": 1, "total": 1}

    @pytest.mark.parametrize("bulk", [False, True], ids=["row", "queryset"])
    def test_deleted_outside_the_editor(self, make_world, bulk):
        world = make_world()
        self.hide_seen_test(world, True)
        if bulk:
            world.problem.test_cases.all().delete()
        else:
            for test in world.problem.test_cases.all():
                test.delete()
        assert shown_to_student(world)["hidden_tests"] == {"passed": 2, "total": 2}

    def test_admin_test_case_endpoint(self, make_world, admin_user):
        world = make_world()
        for test in world.tests:
            response = client_for(admin_user).delete(
                f"/api/admin/problems/{world.problem.slug}/test-cases/{test.id}/"
            )
            assert response.status_code == 204
        assert shown_to_student(world)["hidden_tests"] == {"passed": 1, "total": 1}
        assert len(shown_to_staff(world)) == 2

    def test_unrecorded_flag(self, make_world):
        """Stored by a worker of the previous release during a deploy."""
        world = make_world()
        TestExecution.objects.update(is_hidden=None)
        version = shown_to_student(world)
        assert len(version["test_results"]) == 1
        assert version["hidden_tests"] == {"passed": 1, "total": 1}

        world.problem.test_cases.all().delete()
        assert shown_to_student(world)["hidden_tests"] == {"passed": 2, "total": 2}

    def test_test_deleted_while_the_code_ran(self, make_world):
        """The grade is stored, and the result counts as hidden."""
        world = make_world()
        world.submission.delete()
        world.problem.test_cases.all().delete()
        world.submission = grade(world)
        assert world.submission.score == 100
        assert shown_to_student(world)["hidden_tests"] == {"passed": 2, "total": 2}
        assert len(shown_to_staff(world)) == 2


def is_waiting_for_a_lock(pid):
    with connection.cursor() as cursor:
        cursor.execute("SELECT cardinality(pg_blocking_pids(%s)) > 0", [pid])
        return cursor.fetchone()[0]


@pytest.mark.django_db(transaction=True)
def test_author_deletes_the_tests_while_a_grade_is_being_stored(make_world):
    """The save waits for the grade; both succeed and every result stays."""
    world = make_world()
    started, done = threading.Event(), threading.Event()
    author = {}

    def delete_all_tests():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                author["pid"] = cursor.fetchone()[0]
            started.set()
            author["status"] = put(world, []).status_code
        finally:
            started.set()
            done.set()
            connection.close()

    thread = threading.Thread(target=delete_all_tests)
    with transaction.atomic():
        grade(world)
        thread.start()
        started.wait(10)
        while not done.wait(0.05):
            if is_waiting_for_a_lock(author["pid"]):
                break
    thread.join(10)

    assert author["status"] == 200
    assert TestCase.objects.count() == 0
    assert sorted(
        TestExecution.objects.values_list("test_case", "test_description", "is_hidden")
    ) == [
        (None, "LEAK-description", True),
        (None, "LEAK-description", True),
        (None, "seen-description", False),
        (None, "seen-description", False),
    ]


def test_backfill_copies_from_the_current_test():
    migration = importlib.import_module(
        "purplex.submissions.migrations.0017_backfill_testexecution_test_snapshot"
    )
    hidden = TestExecutionFactory(
        test_case__is_hidden=True, test_case__description="secret"
    )
    visible = TestExecutionFactory(test_case__description="shown")
    recorded = TestExecutionFactory(is_hidden=True, test_description="kept")
    detached = TestExecutionFactory(test_case=None)

    migration.copy_from_tests(apps, SimpleNamespace(connection=connection))

    for row, expected in {
        hidden: (True, "secret"),
        visible: (False, "shown"),
        recorded: (True, "kept"),
        detached: (None, ""),
    }.items():
        row.refresh_from_db()
        assert (row.is_hidden, row.test_description) == expected
