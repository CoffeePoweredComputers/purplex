"""The per-course research export of probes and submissions (issue #171).

Requests go through the API and the assertions read the downloaded zip.
"""

import csv
import io
import zipfile
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from purplex.problems_app.services.probe_research_export_service import (
    EVENT_COLUMNS,
    SUMMARY_COLUMNS,
    ProbeResearchExportService,
)
from purplex.submissions.models import ActivityEvent
from purplex.users_app.models import ConsentType, DataAccessAuditLog
from purplex.utils.anonymization import AnonymizationService
from tests.factories import (
    ActivityEventFactory,
    CourseEnrollmentFactory,
    CourseFactory,
    CourseInstructorFactory,
    CourseProblemSetFactory,
    EiplProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    SubmissionFactory,
    TestCaseFactory,
    UserConsentFactory,
    UserFactory,
    UserProfileFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

ORACLE_CALL = "purplex.problems_app.services.oracle_service.OracleService.call"
CODE_QUEUE = "purplex.problems_app.handlers.probeable_code.handler.enqueue"
EXPLORE_RULES = {"probe_mode": "explore", "probe_first_reminder": False}


def add_to_course(course, problem):
    problem_set = ProblemSetFactory()
    ProblemSetMembershipFactory(problem_set=problem_set, problem=problem)
    CourseProblemSetFactory(course=course, problem_set=problem_set)
    return problem_set


def consent(user, *types, granted=True, **kwargs):
    for consent_type in types:
        UserConsentFactory(
            user=user, consent_type=consent_type, granted=granted, **kwargs
        )


def make_student(*courses, consenting=True, **kwargs):
    student = UserFactory(**kwargs)
    UserProfileFactory(user=student)
    for course in courses:
        CourseEnrollmentFactory(user=student, course=course)
    if consenting:
        consent(student, ConsentType.BEHAVIORAL_TRACKING, ConsentType.RESEARCH_USE)
    return student


def add_probe(student, problem, course=None, value=1, output=2, **kwargs):
    """A probe as the current version records it (schema_version 3)."""
    payload = {
        "input": {"x": value},
        "output": output,
        "success": True,
        "probe_mode": "explore",
        "probes_remaining": None,
        "course_id": course.course_id if course else None,
        "rules": EXPLORE_RULES,
        **kwargs.pop("payload", {}),
    }
    kwargs.setdefault("schema_version", 3)
    return ActivityEventFactory(
        user=student, problem=problem, course=course, payload=payload, **kwargs
    )


def add_old_probe(student, problem, **kwargs):
    """A probe from before the course was recorded."""
    return add_probe(student, problem, schema_version=2, **kwargs)


def add_submission(student, problem, course, problem_set, **kwargs):
    values = {
        "submission_type": problem.problem_type,
        "raw_input": "def mystery(x):\n    return x",
        "execution_status": "completed",
        "completion_status": "incomplete",
        "probe_context": {"schema_version": 1, **EXPLORE_RULES},
        **kwargs,
    }
    return SubmissionFactory(
        user=student,
        problem=problem,
        course=course,
        problem_set=problem_set,
        **values,
    )


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()


@pytest.fixture
def problem():
    return ProbeableCodeProblemFactory()


@pytest.fixture
def problem_set(course_with_team, problem):
    return add_to_course(course_with_team, problem)


@pytest.fixture
def student(course_with_team, problem_set):
    return make_student(course_with_team)


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def url_of(course):
    return reverse("instructor_probe_research_export", args=[course.course_id])


@pytest.fixture
def export(course_with_team, instructor):
    """Download the course's zip as its primary instructor and read it."""

    def download(course=course_with_team):
        response = client_for(instructor).get(url_of(course))
        assert response.status_code == 200
        archive = zipfile.ZipFile(io.BytesIO(b"".join(response.streaming_content)))
        assert archive.testzip() is None
        assert archive.namelist() == ["events.csv", "summaries.csv"]
        raw = {name: archive.read(name) for name in archive.namelist()}
        rows = {
            name: list(csv.DictReader(io.StringIO(data.decode("utf-8"), newline="")))
            for name, data in raw.items()
        }
        return SimpleNamespace(
            events=rows["events.csv"],
            summaries=rows["summaries.csv"],
            files=raw,
            response=response,
        )

    return download


def assert_nowhere(result, *sentinels):
    for name, data in result.files.items():
        for sentinel in sentinels:
            assert str(sentinel).encode() not in data, f"{sentinel} in {name}"


class TestConsent:
    """Refusing students leave no byte in either file."""

    def plant(self, student, problem, course, problem_set):
        add_probe(
            student,
            problem,
            course,
            value="SENTINEL_IN",
            output="SENTINEL_OUT",
        )
        add_submission(
            student, problem, course, problem_set, raw_input="# SENTINEL_CODE"
        )

    def assert_absent(self, result, student):
        assert_nowhere(
            result,
            "SENTINEL_IN",
            "SENTINEL_OUT",
            "SENTINEL_CODE",
            AnonymizationService.anonymize_user_id(student),
        )

    def test_a_student_who_never_consented_is_absent(
        self, export, course_with_team, problem, problem_set, student
    ):
        silent = make_student(course_with_team, consenting=False)
        self.plant(silent, problem, course_with_team, problem_set)
        add_probe(student, problem, course_with_team)
        result = export()
        self.assert_absent(result, silent)
        assert len(result.events) == len(result.summaries) == 1

    @pytest.mark.parametrize(
        "missing", [ConsentType.BEHAVIORAL_TRACKING, ConsentType.RESEARCH_USE]
    )
    def test_either_consent_alone_is_not_enough(
        self, export, course_with_team, problem, problem_set, missing
    ):
        partial = make_student(course_with_team, consenting=False)
        both = {ConsentType.BEHAVIORAL_TRACKING, ConsentType.RESEARCH_USE}
        consent(partial, *(both - {missing}))
        self.plant(partial, problem, course_with_team, problem_set)
        self.assert_absent(export(), partial)

    def test_withdrawing_removes_a_student_from_later_exports(
        self, export, course_with_team, problem, problem_set, student
    ):
        self.plant(student, problem, course_with_team, problem_set)
        assert len(export().events) == 2

        later = timezone.now() + timedelta(seconds=1)
        consent(
            student,
            ConsentType.BEHAVIORAL_TRACKING,
            granted=False,
            granted_at=later,
            withdrawn_at=later,
        )
        result = export()
        self.assert_absent(result, student)
        assert result.events == result.summaries == []

    def test_demo_accounts_are_absent(
        self, export, course_with_team, problem, problem_set
    ):
        visitor = UserFactory()
        UserProfileFactory(user=visitor, demo=True)
        consent(visitor, ConsentType.BEHAVIORAL_TRACKING, ConsentType.RESEARCH_USE)
        self.plant(visitor, problem, course_with_team, problem_set)
        self.assert_absent(export(), visitor)

    def test_the_service_checks_consent_without_the_view(
        self, course_with_team, instructor, problem, problem_set
    ):
        silent = make_student(course_with_team, consenting=False)
        self.plant(silent, problem, course_with_team, problem_set)
        chunks = ProbeResearchExportService.export_course(
            course_with_team, accessor=instructor, ip_address="127.0.0.1"
        )
        archive = zipfile.ZipFile(io.BytesIO(b"".join(chunks)))
        for name in archive.namelist():
            assert b"SENTINEL" not in archive.read(name)
            assert len(archive.read(name).splitlines()) == 1


class TestPrivacy:
    def test_pseudonyms_join_the_files_and_nothing_identifies(
        self, export, course_with_team, problem, problem_set
    ):
        students = [
            make_student(
                course_with_team,
                username=f"hokie_{name}",
                email=f"{name}@vt.example",
                first_name=f"First{name}",
                last_name=f"Last{name}",
            )
            for name in ("ada", "bob")
        ]
        for student in students:
            add_probe(student, problem, course_with_team)
            add_submission(student, problem, course_with_team, problem_set)
        result = export()
        expected = {AnonymizationService.anonymize_user_id(s) for s in students}
        assert {row["user_id"] for row in result.events} == expected
        assert {row["user_id"] for row in result.summaries} == expected
        assert_nowhere(
            result, "hokie_", "@vt.example", "Firstada", "Lastada", "Firstbob"
        )

    def test_another_courses_data_is_absent(
        self, export, course_with_team, problem, student
    ):
        other = CourseFactory(course_id="OTHER-SENTINEL")
        other_set = add_to_course(other, problem)
        CourseEnrollmentFactory(user=student, course=other)
        add_probe(student, problem, other, value="OTHER_IN")
        add_submission(student, problem, other, other_set, raw_input="OTHER_CODE")
        result = export()
        assert_nowhere(result, "OTHER_IN", "OTHER_CODE", "OTHER-SENTINEL")
        assert result.events == result.summaries == []

    def test_hidden_tests_and_the_reference_solution_are_absent(
        self, export, course_with_team, problem, problem_set, student
    ):
        problem.reference_solution = "def mystery(x):\n    return 'REFERENCE'"
        problem.save()
        TestCaseFactory(
            problem=problem, inputs=["HIDDEN_IN"], expected_output="HIDDEN_OUT"
        )
        add_probe(student, problem, course_with_team)
        add_submission(student, problem, course_with_team, problem_set)
        assert_nowhere(export(), "REFERENCE", "HIDDEN_IN", "HIDDEN_OUT")

    def test_other_problem_types_are_absent(self, export, course_with_team, student):
        eipl = EiplProblemFactory()
        eipl_set = add_to_course(course_with_team, eipl)
        add_submission(student, eipl, course_with_team, eipl_set)
        assert export().events == []


class TestPermissions:
    def test_who_may_export(self, course_with_team, instructor, ta_user, admin_user):
        outsider = UserFactory()
        UserProfileFactory(user=outsider, role="instructor")
        CourseInstructorFactory(user=outsider, role="primary")
        role_admin = UserFactory()
        UserProfileFactory(user=role_admin, role="admin")
        expected = {
            make_student(course_with_team): 403,
            outsider: 403,
            ta_user: 403,
            instructor: 200,
            admin_user: 200,
            role_admin: 200,
        }
        url = url_of(course_with_team)
        assert {u: client_for(u).get(url).status_code for u in expected} == expected
        assert APIClient().get(url).status_code in (401, 403)
        # Refused requests export nothing, so they are not in the trail.
        assert DataAccessAuditLog.objects.filter(action="export_research").count() == 3

    def test_unknown_course(self, instructor):
        url = reverse("instructor_probe_research_export", args=["NOPE"])
        assert client_for(instructor).get(url).status_code == 404

    def test_the_audit_entry(
        self, export, course_with_team, instructor, problem, problem_set, student
    ):
        make_student(course_with_team)  # nothing recorded: not in the export
        add_probe(student, problem, course_with_team)
        add_submission(student, problem, course_with_team, problem_set)
        export()
        entry = DataAccessAuditLog.objects.get(action="export_research")
        assert entry.accessor == instructor
        assert entry.target_user_ids == [student.id]
        assert entry.record_count == 2
        assert entry.ip_address == "127.0.0.1"
        assert entry.query_parameters == {
            "export": "probe_research",
            "course": course_with_team.course_id,
            "probes_without_course": 0,
        }

    def test_the_audit_entry_is_written_before_any_data_leaves(
        self, course_with_team, instructor, student
    ):
        response = client_for(instructor).get(url_of(course_with_team))
        assert DataAccessAuditLog.objects.filter(action="export_research").exists()
        response.close()


class TestEvents:
    def test_columns_are_stable(self, export):
        result = export()
        headers = [
            data.decode().splitlines()[0].split(",") for data in result.files.values()
        ]
        assert headers == [EVENT_COLUMNS, SUMMARY_COLUMNS]

    def test_probes_and_submissions_are_merged_in_time_order(
        self, export, course_with_team, problem, problem_set, student
    ):
        other = make_student(course_with_team)
        first = add_probe(student, problem, course_with_team)
        second = add_submission(student, problem, course_with_team, problem_set)
        third = add_probe(other, problem, course_with_team)
        fourth = add_submission(other, problem, course_with_team, problem_set)
        events = export().events
        assert [(e["event_type"], e["event_id"]) for e in events] == [
            ("probe", str(first.id)),
            ("submission", str(second.submission_id)),
            ("probe", str(third.id)),
            ("submission", str(fourth.submission_id)),
        ]
        times = [datetime.fromisoformat(e["timestamp"]) for e in events]
        assert times == sorted(times)
        assert times[0] == first.timestamp
        assert all(e["timestamp"].endswith("+00:00") for e in events)
        assert events[1]["problem_set_slug"] == problem_set.slug

    def test_the_mode_in_force_is_kept_when_the_problem_changes(
        self, export, course_with_team, problem, problem_set, student
    ):
        """Through the real endpoints: the export shows the past, not today."""
        client = client_for(student)

        def ask(value):
            response = client.post(
                reverse("probe_oracle", args=[problem.slug]),
                {"input": {"x": value}, "course_id": course_with_team.course_id},
                format="json",
            )
            assert response.status_code == 200

        def submit():
            response = client.post(
                reverse("submit_activity"),
                {
                    "problem_slug": problem.slug,
                    "problem_set_slug": problem_set.slug,
                    "course_id": course_with_team.course_id,
                    "raw_input": "def mystery(x):\n    return x * 2",
                    "probe_reminder": "accepted",
                },
                format="json",
            )
            assert response.status_code in (200, 201, 202), response.data

        def change(**fields):
            for name, value in fields.items():
                setattr(problem, name, value)
            problem.save()

        with (
            patch(ORACLE_CALL, return_value={"ok": True, "result": 4}),
            patch(CODE_QUEUE, return_value=SimpleNamespace(id="task")),
        ):
            ask(1)
            change(probe_mode="timed", max_probes=4, refill_seconds=90)
            ask(2)
            change(
                probe_mode="cooldown",
                max_probes=7,
                cooldown_attempts=2,
                cooldown_refill=3,
                probe_first_reminder=True,
            )
            submit()
            change(probe_mode="explore", probe_first_reminder=False)

        rules = [
            "probe_mode",
            "max_probes",
            "refill_seconds",
            "cooldown_attempts",
            "cooldown_refill",
            "probe_first_reminder",
        ]
        result = export()
        assert [[e[c] for c in rules] for e in result.events] == [
            ["explore", "", "", "", "", "false"],
            ["timed", "4", "90", "", "", "false"],
            ["cooldown", "7", "", "2", "3", "true"],
        ]
        assert result.events[1]["probes_remaining"] == "3"
        assert result.events[2]["probes_since_last_submission"] == "2"
        assert result.events[2]["reminder"] == "accepted"
        assert result.summaries[0]["probe_modes"] == "explore;timed;cooldown"

    def test_probe_and_submission_cells(
        self, export, course_with_team, problem, problem_set, student
    ):
        add_probe(student, problem, course_with_team, value="é", output=None)
        add_probe(student, problem, course_with_team, value="é", output=None)
        add_probe(
            student,
            problem,
            course_with_team,
            payload={"success": False, "output": None},
        )
        add_submission(
            student,
            problem,
            course_with_team,
            problem_set,
            raw_input='print("a, b")\nx',
            score=40,
        )
        first, second, refused, submission = export().events
        assert first["probe_input"] == '{"x": "é"}'
        assert first["probe_output"] == "null"
        assert first["probe_answered"] == "true"
        assert [e["probe_is_duplicate"] for e in (first, second, refused)] == [
            "false",
            "true",
            "false",
        ]
        assert refused["probe_answered"] == "false"
        assert refused["probe_output"] == ""
        assert submission["submission_text"] == 'print("a, b")\nx'
        assert submission["score"] == "40"
        assert submission["passed_all_tests"] == "false"
        assert submission["probe_input"] == ""

    @pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r", "\n"])
    def test_formulas_in_student_text_are_neutralised(
        self, export, course_with_team, problem, problem_set, student, start
    ):
        text = f"{start}HYPERLINK(1)"
        add_probe(student, problem, course_with_team, value=text, output=text)
        add_submission(student, problem, course_with_team, problem_set, raw_input=text)
        probe, submission = export().events
        assert submission["submission_text"] == f"'{text}"
        formula = ("=", "+", "-", "@", "\t", "\r", "\n")
        for event in (probe, submission):
            assert not [c for c, v in event.items() if v.startswith(formula)]

    def test_a_negative_number_stays_a_number(
        self, export, course_with_team, problem, problem_set, student
    ):
        add_probe(student, problem, course_with_team, output=-5)
        assert export().events[0]["probe_output"] == "-5"


class TestSummaries:
    def summary(self, result):
        assert len(result.summaries) == 1
        return result.summaries[0]

    def test_the_counts(self, export, course_with_team, problem, problem_set, student):
        def submit(**kwargs):
            return add_submission(
                student, problem, course_with_team, problem_set, **kwargs
            )

        first = add_probe(student, problem, course_with_team, value=1)
        add_probe(student, problem, course_with_team, value=1)
        add_probe(student, problem, course_with_team, payload={"success": False})
        first_submission = submit(score=50)
        last_probe = add_probe(student, problem, course_with_team, value=3)
        submit(execution_status="pending")
        # Nothing to test: passed_all_tests is true and the score is 0.
        submit(passed_all_tests=True, score=0)
        passed = submit(passed_all_tests=True, score=100)
        last = submit(score=20)

        row = self.summary(export())
        times = {k: row.pop(k) for k in list(row) if k.endswith("_at")}
        assert row == {
            "user_id": AnonymizationService.anonymize_user_id(student),
            "course_id": course_with_team.course_id,
            "problem_slug": problem.slug,
            "problem_type": "probeable_code",
            "programming_language": "python",
            "sequence": "PPFPUFSF",
            "probe_count": "3",
            "duplicate_probe_count": "1",
            "unanswered_probe_count": "1",
            "submission_count": "5",
            "failed_submission_count": "3",
            "passed_submission_count": "1",
            "ungraded_submission_count": "1",
            "probes_before_first_submission": "2",
            "probes_per_submission": "0.6",
            "submission_only": "false",
            "best_score": "100",
            "probe_modes": "explore",
            "probes_without_course": "0",
        }
        assert {k: datetime.fromisoformat(v) for k, v in times.items()} == {
            "first_event_at": first.timestamp,
            "last_event_at": last.submitted_at,
            "first_probe_at": first.timestamp,
            "last_probe_at": last_probe.timestamp,
            "first_submission_at": first_submission.submitted_at,
            "last_submission_at": last.submitted_at,
            "first_passed_at": passed.submitted_at,
        }

    def test_one_correct_submission_and_no_probe_is_submission_only(
        self, export, course_with_team, problem, problem_set, student
    ):
        add_submission(
            student,
            problem,
            course_with_team,
            problem_set,
            passed_all_tests=True,
            score=100,
        )
        row = self.summary(export())
        assert (row["sequence"], row["submission_only"]) == ("S", "true")
        assert row["probes_before_first_submission"] == "0"
        assert row["probes_per_submission"] == "0.0"

    def test_probes_without_a_submission(
        self, export, course_with_team, problem, student
    ):
        add_probe(student, problem, course_with_team)
        row = self.summary(export())
        assert row["probes_before_first_submission"] == ""
        assert row["probes_per_submission"] == ""
        assert row["best_score"] == ""
        assert row["submission_only"] == "false"

    def test_one_row_per_student_and_problem(self, export, course_with_team, student):
        spec = ProbeableSpecProblemFactory()
        add_to_course(course_with_team, spec)
        code = ProbeableCodeProblemFactory()
        add_to_course(course_with_team, code)
        other = make_student(course_with_team)
        for who in (student, other):
            for problem in (spec, code):
                add_probe(who, problem, course_with_team)
        rows = [(r["user_id"], r["problem_slug"]) for r in export().summaries]
        assert rows == sorted(set(rows))
        assert len(rows) == 4


class TestCourseOfAProbe:
    """Recorded from now on; inferred for old events only when unambiguous."""

    def ask(self, user, problem, **data):
        with patch(ORACLE_CALL, return_value={"ok": True, "result": 4}):
            response = client_for(user).post(
                reverse("probe_oracle", args=[problem.slug]),
                {"input": {"x": 1}, **data},
                format="json",
            )
        assert response.status_code == 200
        return ActivityEvent.objects.get(user=user)

    def test_a_probe_asked_in_a_course_records_it(
        self, course_with_team, problem, student
    ):
        event = self.ask(student, problem, course_id=course_with_team.course_id)
        assert event.course == course_with_team
        assert event.schema_version == 3

    def test_a_new_probe_asked_outside_a_course_is_never_inferred(
        self, export, problem, student
    ):
        event = self.ask(student, problem)
        assert event.course is None
        result = export()
        assert result.events == result.summaries == []

    def test_an_old_probe_with_one_possible_course_is_inferred(
        self, export, problem, student
    ):
        elsewhere = CourseFactory()  # enrolled, but without the problem
        CourseEnrollmentFactory(user=student, course=elsewhere)
        event = add_old_probe(student, problem)
        result = export()
        assert [(e["event_id"], e["course_source"]) for e in result.events] == [
            (str(event.id), "inferred")
        ]
        assert result.summaries[0]["probe_count"] == "1"

    def test_a_first_version_event_has_the_mode_but_no_settings(
        self, export, course_with_team, problem, student
    ):
        ActivityEventFactory(
            user=student,
            problem=problem,
            payload={
                "input": {"x": 1},
                "output": 2,
                "success": True,
                "probe_mode": "block",
                "probes_remaining": 3,
                "course_id": None,
            },
        )
        event = export().events[0]
        assert (event["probe_mode"], event["max_probes"]) == ("block", "")
        assert event["schema_version"] == "1"

    def test_the_course_named_in_an_old_payload_is_used(
        self, export, course_with_team, problem, student
    ):
        other = CourseFactory()
        add_to_course(other, problem)
        CourseEnrollmentFactory(user=student, course=other)
        here = course_with_team.course_id.lower()
        event = add_old_probe(student, problem, payload={"course_id": here})
        add_old_probe(student, problem, payload={"course_id": other.course_id})
        result = export()
        assert [(e["event_id"], e["course_source"]) for e in result.events] == [
            (str(event.id), "recorded")
        ]
        assert result.summaries[0]["probes_without_course"] == "0"

    @pytest.mark.parametrize("evidence", ["enrollment", "past", "submission"])
    def test_an_old_probe_two_courses_can_explain_is_left_out_and_counted(
        self, export, course_with_team, problem, problem_set, student, evidence
    ):
        other = CourseFactory()
        if evidence == "submission":
            # The problem was taken out of the other course since.
            add_submission(student, problem, other, ProblemSetFactory())
        else:
            add_to_course(other, problem)
            CourseEnrollmentFactory(
                user=student, course=other, is_active=evidence == "enrollment"
            )
        for value in ("AMBIGUOUS_1", "AMBIGUOUS_2", "AMBIGUOUS_3"):
            add_old_probe(student, problem, value=value)
        add_submission(
            student,
            problem,
            course_with_team,
            problem_set,
            passed_all_tests=True,
            score=100,
        )
        result = export()
        assert_nowhere(result, "AMBIGUOUS_")
        assert [e["event_type"] for e in result.events] == ["submission"]
        row = result.summaries[0]
        assert row["probes_without_course"] == "3"
        assert row["probe_count"] == "0"
        # Not called "submission only": the probes left out may be from here.
        assert row["submission_only"] == ""
        entry = DataAccessAuditLog.objects.get(action="export_research")
        assert entry.query_parameters["probes_without_course"] == 3
        assert entry.record_count == 1

    def test_left_out_probes_alone_still_give_a_summary_row(
        self, export, course_with_team, problem, student
    ):
        other = CourseFactory()
        add_to_course(other, problem)
        CourseEnrollmentFactory(user=student, course=other)
        add_old_probe(student, problem)
        result = export()
        assert result.events == []
        assert result.summaries[0]["probes_without_course"] == "1"
        assert result.summaries[0]["first_event_at"] == ""

    def test_an_old_probe_no_course_explains_is_not_this_courses(
        self, export, course_with_team, student
    ):
        add_old_probe(student, ProbeableCodeProblemFactory())
        result = export()
        assert result.events == result.summaries == []
        entry = DataAccessAuditLog.objects.get(action="export_research")
        assert entry.query_parameters["probes_without_course"] == 0


class TestStreaming:
    def test_the_response_streams_and_queries_do_not_grow_with_rows(
        self,
        course_with_team,
        instructor,
        problem,
        problem_set,
        student,
    ):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def queries():
            client = client_for(instructor)
            with CaptureQueriesContext(connection) as captured:
                response = client.get(url_of(course_with_team))
                assert response.streaming
                chunks = list(response.streaming_content)
            assert len(chunks) > 1
            return len(captured)

        add_probe(student, problem, course_with_team)
        add_submission(student, problem, course_with_team, problem_set)
        few = queries()
        for value in range(30):
            add_probe(student, problem, course_with_team, value=value)
            add_submission(student, problem, course_with_team, problem_set)
        assert queries() == few
