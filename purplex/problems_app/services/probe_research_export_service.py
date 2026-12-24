"""
Research export of how a course's students probed and submitted (issue #171).

A zip of two CSV files that join on ``user_id``: ``events.csv``, one row per
probe and per submission in time order, and ``summaries.csv``, one row per
student and problem. The columns and the rules are documented in
docs/reference/PROBE_RESEARCH_EXPORT.md; change both together.
"""

import csv
import heapq
import json
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from io import StringIO
from typing import TYPE_CHECKING, Any

from django.utils import timezone

from purplex.submissions.activity_event_repository import ActivityEventRepository
from purplex.submissions.repositories import SubmissionRepository
from purplex.users_app.repositories import AuditLogRepository, ConsentRepository
from purplex.utils.anonymization import AnonymizationService

from ..repositories import CourseEnrollmentRepository, ProblemRepository

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from purplex.problems_app.models import Course, Problem

EVENTS_FILE = "events.csv"
SUMMARIES_FILE = "summaries.csv"

# The mode in force and the settings it uses (probe_modes.probe_rules_snapshot).
RULE_COLUMNS = [
    "probe_mode",
    "max_probes",
    "refill_seconds",
    "cooldown_attempts",
    "cooldown_refill",
    "probe_first_reminder",
]

EVENT_COLUMNS = [
    "user_id",
    "course_id",
    "problem_slug",
    "problem_type",
    "programming_language",
    "problem_set_slug",
    "event_type",
    "event_id",
    "timestamp",
    "course_source",
    *RULE_COLUMNS,
    "probe_input",
    "probe_output",
    "probe_answered",
    "probe_is_duplicate",
    "probes_remaining",
    "submission_text",
    "execution_status",
    "completion_status",
    "score",
    "passed_all_tests",
    "probes_since_last_submission",
    "reminder",
    "schema_version",
]

SUMMARY_COLUMNS = [
    "user_id",
    "course_id",
    "problem_slug",
    "problem_type",
    "programming_language",
    "sequence",
    "probe_count",
    "duplicate_probe_count",
    "unanswered_probe_count",
    "submission_count",
    "failed_submission_count",
    "passed_submission_count",
    "ungraded_submission_count",
    "probes_before_first_submission",
    "probes_per_submission",
    "submission_only",
    "best_score",
    "probe_modes",
    "first_event_at",
    "last_event_at",
    "first_probe_at",
    "last_probe_at",
    "first_submission_at",
    "last_submission_at",
    "first_passed_at",
    "probes_without_course",
]

# A spreadsheet runs a cell that starts with one of these as a formula.
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n")

RECORDED = "recorded"
INFERRED = "inferred"
AMBIGUOUS = "ambiguous"

StudentProblem = tuple[int, int]


@dataclass
class _Tally:
    """What one student did on one problem, for the summary row."""

    letters: list[str] = field(default_factory=list)
    seen_inputs: set[str] = field(default_factory=set)
    duplicates: int = 0
    unanswered: int = 0
    before_first_submission: int = 0
    best_score: int | None = None
    modes: list[str] = field(default_factory=list)
    probe_times: list[datetime] = field(default_factory=list)
    submission_times: list[datetime] = field(default_factory=list)
    first_passed_at: datetime | None = None

    def note_mode(self, mode: str | None) -> None:
        if mode and mode not in self.modes:
            self.modes.append(mode)

    def add_probe(self, at: datetime, probe_input: Any, answered: bool) -> bool:
        """Count a probe; whether the same question was answered before."""
        _extend(self.probe_times, at)
        key = json.dumps(probe_input, sort_keys=True)
        duplicate = key in self.seen_inputs
        if not answered:
            self.unanswered += 1
            return duplicate
        self.seen_inputs.add(key)
        self.duplicates += duplicate
        self.letters.append("P")
        if not self.submission_times:
            self.before_first_submission += 1
        return duplicate

    def add_submission(self, at: datetime, row: dict[str, Any]) -> None:
        _extend(self.submission_times, at)
        if row["execution_status"] != "completed":
            self.letters.append("U")
            return
        self.best_score = max(self.best_score or 0, row["score"])
        # passed_all_tests is also true when there was nothing to test: score 0.
        passed = row["passed_all_tests"] and row["score"] > 0
        self.letters.append("S" if passed else "F")
        if passed and self.first_passed_at is None:
            self.first_passed_at = at


def _extend(span: list[datetime], at: datetime) -> None:
    """Keep the first and last time seen; events arrive in time order."""
    span[1:] = [at]


class _Attribution:
    """Which old probes belong to the exported course.

    Probes recorded before PROBE_COURSE_SCHEMA_VERSION have no course. One is
    attributed only when a single course can explain it: the student is or was
    enrolled in the course and it contains the problem, or they submitted to
    the problem in it.
    """

    def __init__(
        self,
        course: "Course",
        user_ids: list[int],
        submissions: list[dict[str, Any]],
    ):
        self.course = course
        self.enrolled = CourseEnrollmentRepository.get_problems_by_enrollment(user_ids)
        self.submitted: dict[StudentProblem, set[int]] = defaultdict(set)
        for group in submissions:
            key = (group["user_id"], group["problem_id"])
            self.submitted[key].add(group["course_id"])

    def source(self, probe: dict[str, Any]) -> str | None:
        """How ``probe`` belongs to the course; None when it does not."""
        if probe["course_id"] is not None:
            return RECORDED
        if probe["claimed_course"]:
            # Checked against the student's enrollment when it was recorded.
            claimed = probe["claimed_course"].lower()
            return RECORDED if claimed == self.course.course_id.lower() else None
        user_id, problem_id = probe["user_id"], probe["problem_id"]
        courses = {
            course_id
            for course_id, problems in self.enrolled.get(user_id, {}).items()
            if problem_id in problems
        } | self.submitted.get((user_id, problem_id), set())
        if self.course.id not in courses:
            return None
        return INFERRED if len(courses) == 1 else AMBIGUOUS


class ProbeResearchExportService:
    """Builds the export; see the module docstring."""

    @classmethod
    def export_course(
        cls, course: "Course", accessor: "User", ip_address: str
    ) -> Iterator[bytes]:
        """The zip of both files, in chunks.

        Consent is checked here, whoever calls: only students whose latest
        records allow it are read at all. The audit entry is written before
        the first byte leaves, so an interrupted download is logged too.
        """
        until = timezone.now()
        students = ConsentRepository.get_probe_export_students(course)
        user_ids = [student.id for student in students]

        submissions = SubmissionRepository.count_probeable_by_course(user_ids, until)
        attribution = _Attribution(course, user_ids, submissions)

        counts: Counter[StudentProblem] = Counter()
        left_out: Counter[StudentProblem] = Counter()
        for group in submissions:
            if group["course_id"] == course.id:
                key = (group["user_id"], group["problem_id"])
                counts[key] += group["submissions"]
        for group in ActivityEventRepository.count_probes_for_course(
            course, user_ids, until
        ):
            key = (group["user_id"], group["problem_id"])
            source = attribution.source(group)
            if source == AMBIGUOUS:
                left_out[key] += group["probes"]
            elif source:
                counts[key] += group["probes"]

        AuditLogRepository.record_research_export(
            accessor=accessor,
            ip_address=ip_address,
            student_ids=sorted({user_id for user_id, _ in (*counts, *left_out)}),
            parameters={
                "export": "probe_research",
                "course": course.course_id,
                "probes_without_course": left_out.total(),
            },
            record_count=counts.total(),
        )

        problems = ProblemRepository.get_problems_by_ids(
            {problem_id for _, problem_id in (*counts, *left_out)}
        )
        pseudonyms = {
            student.id: AnonymizationService.anonymize_user_id(student)
            for student in students
        }
        # The events file fills the tallies that the summaries file reads.
        tallies: dict[StudentProblem, _Tally] = defaultdict(_Tally)
        return _zip_chunks(
            [
                (
                    EVENTS_FILE,
                    EVENT_COLUMNS,
                    cls._event_rows(
                        attribution, problems, pseudonyms, tallies, user_ids, until
                    ),
                ),
                (
                    SUMMARIES_FILE,
                    SUMMARY_COLUMNS,
                    cls._summary_rows(course, problems, pseudonyms, tallies, left_out),
                ),
            ]
        )

    @classmethod
    def _event_rows(
        cls,
        attribution: _Attribution,
        problems: dict[int, "Problem"],
        pseudonyms: dict[int, str],
        tallies: dict[StudentProblem, _Tally],
        user_ids: list[int],
        until: datetime,
    ) -> Iterator[dict[str, Any]]:
        """Probes and submissions of the course, merged in time order."""
        course = attribution.course
        probes = ActivityEventRepository.iter_probes_for_course(course, user_ids, until)
        submissions = SubmissionRepository.iter_probeable_for_course(
            course, user_ids, until
        )
        merged = heapq.merge(
            ((probe["timestamp"], 0, probe) for probe in probes),
            ((row["submitted_at"], 1, row) for row in submissions),
            key=lambda item: item[:2],
        )
        for at, is_submission, record in merged:
            source = RECORDED if is_submission else attribution.source(record)
            problem = problems.get(record["problem_id"])
            # None: committed after the counts were read, so its problem is unknown.
            if source not in (RECORDED, INFERRED) or problem is None:
                continue
            tally = tallies[(record["user_id"], problem.id)]
            describe = cls._submission_cells if is_submission else cls._probe_cells
            yield {
                "user_id": pseudonyms[record["user_id"]],
                "course_id": course.course_id,
                "problem_slug": problem.slug,
                "problem_type": problem.problem_type,
                "programming_language": problem.programming_language,
                "timestamp": at,
                "course_source": source,
                **describe(at, record, tally),
            }

    @staticmethod
    def _probe_cells(
        at: datetime, probe: dict[str, Any], tally: _Tally
    ) -> dict[str, Any]:
        payload = probe["payload"]
        answered = bool(payload.get("success"))
        # Before schema_version 2 only the mode was recorded.
        rules = payload.get("rules") or {"probe_mode": payload.get("probe_mode")}
        tally.note_mode(rules.get("probe_mode"))
        duplicate = tally.add_probe(at, payload.get("input"), answered)
        return {
            "event_type": "probe",
            "event_id": probe["id"],
            **{column: rules.get(column) for column in RULE_COLUMNS},
            "probe_input": _json_cell(payload.get("input")),
            "probe_output": _json_cell(payload.get("output")) if answered else None,
            "probe_answered": answered,
            "probe_is_duplicate": duplicate,
            "probes_remaining": payload.get("probes_remaining"),
            "schema_version": probe["schema_version"],
        }

    @staticmethod
    def _submission_cells(
        at: datetime, row: dict[str, Any], tally: _Tally
    ) -> dict[str, Any]:
        context = row["probe_context"]
        tally.note_mode(context.get("probe_mode"))
        tally.add_submission(at, row)
        return {
            "event_type": "submission",
            "event_id": str(row["submission_id"]),
            "problem_set_slug": row["problem_set__slug"],
            "programming_language": row["programming_language"],
            **{column: context.get(column) for column in RULE_COLUMNS},
            "submission_text": row["raw_input"],
            "execution_status": row["execution_status"],
            "completion_status": row["completion_status"],
            "score": row["score"],
            "passed_all_tests": row["passed_all_tests"],
            "probes_since_last_submission": context.get("probes_since_last_submission"),
            "reminder": context.get("reminder"),
            "schema_version": context.get("schema_version"),
        }

    @staticmethod
    def _summary_rows(
        course: "Course",
        problems: dict[int, "Problem"],
        pseudonyms: dict[int, str],
        tallies: dict[StudentProblem, _Tally],
        left_out: Counter[StudentProblem],
    ) -> Iterator[dict[str, Any]]:
        """One row per student and problem, by pseudonym then problem.

        A generator, so it reads the tallies after the events are written.
        """
        keys = sorted(
            {*tallies, *left_out},
            key=lambda key: (pseudonyms[key[0]], problems[key[1]].slug),
        )
        for key in keys:
            user_id, problem_id = key
            problem, tally = problems[problem_id], tallies[key]
            letters = Counter(tally.letters)
            submissions = letters["S"] + letters["F"] + letters["U"]
            times = tally.probe_times + tally.submission_times
            submission_only = tally.letters == ["S"] and not tally.unanswered
            yield {
                "user_id": pseudonyms[user_id],
                "course_id": course.course_id,
                "problem_slug": problem.slug,
                "problem_type": problem.problem_type,
                "programming_language": problem.programming_language,
                "sequence": "".join(tally.letters),
                "probe_count": letters["P"],
                "duplicate_probe_count": tally.duplicates,
                "unanswered_probe_count": tally.unanswered,
                "submission_count": submissions,
                "failed_submission_count": letters["F"],
                "passed_submission_count": letters["S"],
                "ungraded_submission_count": letters["U"],
                "probes_before_first_submission": (
                    tally.before_first_submission if submissions else None
                ),
                "probes_per_submission": (
                    round(letters["P"] / submissions, 4) if submissions else None
                ),
                # Unknown when probes were left out: they may be this student's.
                "submission_only": None if left_out[key] else submission_only,
                "best_score": tally.best_score,
                "probe_modes": ";".join(tally.modes),
                "first_event_at": min(times, default=None),
                "last_event_at": max(times, default=None),
                "first_probe_at": min(tally.probe_times, default=None),
                "last_probe_at": max(tally.probe_times, default=None),
                "first_submission_at": min(tally.submission_times, default=None),
                "last_submission_at": max(tally.submission_times, default=None),
                "first_passed_at": tally.first_passed_at,
                "probes_without_course": left_out[key],
            }


def _json_cell(value: Any) -> Any:
    """A value as JSON text. A number stays one: ``-5`` is not a formula."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return json.dumps(value, ensure_ascii=False)


def _cell(value: Any) -> Any:
    """What goes in the file for ``value``."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="microseconds")
    if isinstance(value, str) and value.startswith(_FORMULA_STARTS):
        return f"'{value}"
    return value


class _Outbox:
    """The write-only file a zip is written to; what is in it goes out next."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def write(self, data: bytes) -> int:
        self._parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        """Part of the file interface; nothing is held back."""

    def take(self) -> bytes:
        data = b"".join(self._parts)
        self._parts.clear()
        return data


def _zip_chunks(
    files: Iterable[tuple[str, list[str], Iterator[dict[str, Any]]]],
) -> Iterator[bytes]:
    """Zip CSV files row by row, without holding a whole file in memory."""
    outbox = _Outbox()
    with zipfile.ZipFile(outbox, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, columns, rows in files:
            with archive.open(name, "w") as entry:
                line = StringIO(newline="")
                writer = csv.writer(line)
                writer.writerow(columns)
                entry.write(line.getvalue().encode())
                for row in rows:
                    line.seek(0)
                    line.truncate()
                    writer.writerow([_cell(row.get(column)) for column in columns])
                    entry.write(line.getvalue().encode())
                    if chunk := outbox.take():
                        yield chunk
    yield outbox.take()
