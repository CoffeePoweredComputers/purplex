# Probe research export

A zip with two CSV files about one course's Probeable Code and Probeable Spec
problems: `events.csv` (one row per question asked, called a probe here, and per
submission, in time order) and `summaries.csv` (one row per student and
problem). They join on `user_id`. Nothing here affects grades.

- **Where**: "Download research data" on the instructor's course page, or
  `GET /api/instructor/courses/<course_id>/research-export/`.
- **Who**: the course's primary instructors, and admins. TAs may not: the
  site-wide research export (`/api/admin/research/export/`) is for admins only,
  and this one is opened up no further than the people responsible for the
  course.
- **Audit**: each export writes a `DataAccessAuditLog` entry
  (`export_research`) before the first byte is sent, with the students in it,
  the number of event rows and the number of probes left out.
- **Code**: `ProbeResearchExportService`. Change the columns there and here.

## Which students are in it

Only students for whom all of these hold when the export is made:

- their latest `BEHAVIORAL_TRACKING` consent record is a grant;
- their latest `RESEARCH_USE` consent record is a grant, the rule of every
  research export;
- the account still exists and is not an anonymous demo account.

Withdrawing either consent removes a student, with everything they did before,
from all later exports. Files downloaded earlier are not recalled.

`user_id` is the project's pseudonym (`AnonymizationService`, 16 hex
characters), the same in both files, in every course and in the site-wide
export. It is a hash of the account, not a secret: someone who knows a
student's database id and username can compute it. There is no name, email or
username column, but `submission_text` and `probe_input` are what students
typed, and a student can type their name in a comment. Read them before sharing.

The files hold no hidden tests, test results per case or reference solutions.
`probe_output` is what the student was shown.

## Which course a probe belongs to

Probes record their course since `schema_version` 3. A newer probe without a
course was asked outside any course and is in no course's export.

Older probes did not record it. For those:

1. If the event's payload names a course (checked against the student's
   enrollment at the time), it belongs to that course.
2. Otherwise, the possible courses are those where the student is or was
   enrolled and that contain the problem now, plus those where the student
   submitted to the problem. If there is exactly one, the probe belongs to it
   (`course_source` is `inferred`).
3. If there are several, the probe is **left out** of every course's
   `events.csv` and of all counts, and `probes_without_course` in
   `summaries.csv` says how many were left out for that student and problem, in
   each possible course's file. In such a row the
   probe counts, `sequence` and the ratios are lower bounds.
4. If there is none, the probe is in no course's export and is not counted.

The inference cannot see a problem that was opened outside a course by a student
who is also enrolled in one course that has it. To use recorded facts only, drop
the `inferred` rows.

Probes of a problem that was deleted since are not exported.

## Format

UTF-8 without a byte order mark, comma separated, one header row, columns in
the order below. Times are ISO 8601 in UTC with microseconds
(`2026-12-23T15:04:05.000000+00:00`). Booleans are `true` and `false`. An empty
cell means not applicable or not recorded.

A text cell that starts with `=`, `+`, `-`, `@`, a tab or a line break gets a
`'` in front, so that a spreadsheet does not run it as a formula. Remove it to
get the original text. Numbers, such as a `probe_output` of `-5`, are unchanged.

### `events.csv`

| Column | Rows | Meaning |
|---|---|---|
| `user_id` | all | pseudonym |
| `course_id` | all | the exported course |
| `problem_slug` | all | |
| `problem_type` | all | `probeable_code` or `probeable_spec` |
| `programming_language` | all | of the submission; for a probe, of the problem today |
| `problem_set_slug` | submission | probes do not record it |
| `event_type` | all | `probe` or `submission` |
| `event_id` | all | the event's number, or the submission's UUID (`submission_id` in the site-wide export) |
| `timestamp` | all | when the question was asked or the answer submitted |
| `course_source` | all | `recorded` or `inferred`, see above |
| `probe_mode` | all | mode in force at that moment: `explore`, `timed`, `cooldown`, or `block` (removed in December 2026) |
| `max_probes`, `refill_seconds`, `cooldown_attempts`, `cooldown_refill` | all | settings in force; only those the mode uses |
| `probe_first_reminder` | all | whether the reminder was on |
| `probe_input` | probe | JSON object, parameter to value |
| `probe_output` | probe | JSON value the student was shown; empty when there was no answer |
| `probe_answered` | probe | `false` when no question was left, or the reference solution failed or timed out |
| `probe_is_duplicate` | probe | the student already got an answer to the same input on this problem |
| `probes_remaining` | probe | after this probe; empty when unlimited |
| `submission_text` | submission | the code or explanation as submitted |
| `execution_status` | submission | `completed` once graded |
| `completion_status` | submission | `incomplete`, `partial` or `complete` |
| `score` | submission | 0 to 100; 0 until graded |
| `passed_all_tests` | submission | also `true` when no code could be generated from an explanation; the score is 0 then |
| `probes_since_last_submission` | submission | as counted when submitting, in any course |
| `reminder` | submission | `not_shown`, `accepted` or `declined` |
| `schema_version` | all | of the event's payload, or of the submission's `probe_context` |

Settings, `probes_since_last_submission` and `reminder` are empty for rows
from before they were recorded (December 2026). The last two are also empty
when the student had not consented to tracking at that time.

### `summaries.csv`

A row exists for each student and problem with at least one event or one probe
left out. A student who did nothing on a problem has no row.

| Column | Meaning |
|---|---|
| `user_id`, `course_id`, `problem_slug`, `problem_type`, `programming_language` | as above; the language is the problem's today |
| `sequence` | one letter per event in time order: `P` answered probe, `F` failing submission, `S` successful submission (passed all tests with a score above 0), `U` submission that was not graded |
| `probe_count` | answered probes, duplicates included |
| `duplicate_probe_count` | of those, repeats of an input already answered |
| `unanswered_probe_count` | probes that got no answer; in no other count |
| `submission_count` | all submissions |
| `failed_submission_count`, `passed_submission_count`, `ungraded_submission_count` | `F`, `S` and `U` |
| `probes_before_first_submission` | answered probes; empty without a submission |
| `probes_per_submission` | `probe_count / submission_count`; empty without a submission |
| `submission_only` | the student's whole record is one successful submission and no probe, not even an unanswered one. Empty when probes were left out |
| `best_score` | highest graded score |
| `probe_modes` | modes that were in force, in order of first use, joined by `;` |
| `first_event_at`, `last_event_at` | |
| `first_probe_at`, `last_probe_at` | unanswered probes included |
| `first_submission_at`, `last_submission_at` | |
| `first_passed_at` | first `S` |
| `probes_without_course` | probes left out because their course is ambiguous |

Not in the files, because Purplex does not have them yet: default probes (every
probe is typed by the student) and productive-question counts (they need
problem variants).
