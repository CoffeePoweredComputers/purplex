# Problem Types Catalog

This document catalogs all problem/activity types in Purplex, both implemented and planned.

## Architecture Overview

Purplex uses a polymorphic model hierarchy with a handler pattern for extensibility:

```
Problem (PolymorphicModel base)
  |
  +-- StaticProblem (abstract) - No code execution
  |     |
  |     +-- McqProblem (implemented)
  |     +-- RefuteProblem (implemented)
  |     +-- ShortAnswerProblem (planned)
  |
  +-- SpecProblem (abstract) - NL -> LLM -> Code -> Test
        |
        +-- EiplProblem (implemented)
        +-- PromptProblem (implemented)
        +-- DebugFixProblem (implemented)
        +-- ProbeableCodeProblem (implemented)
        +-- ProbeableSpecProblem (implemented)
```

Each problem type has a corresponding handler in `purplex/problems_app/handlers/`.

---

## Implemented Types

### EiPL (Explain in Plain Language)

**Status**: Implemented
**Type Identifier**: `eipl`
**Base Class**: `SpecProblem`
**Processing Model**: Asynchronous (Celery)

**Purpose**: Students describe what code does in natural language. The system generates code variations from the description and tests them.

**Key Fields**:
- `reference_solution` - Reference implementation for test validation
- `function_signature` - Function signature with type hints
- `function_name` - Auto-extracted from reference solution
- `segmentation_config` - Segmentation analysis settings
- `segmentation_threshold` - Max segments for high-level comprehension

**Pipeline**:
1. Student submits natural language description
2. LLM generates multiple code variations (typically 3)
3. Each variation runs against test cases in Docker containers
4. Segmentation analysis evaluates comprehension depth
5. Score based on test pass rate and segmentation quality

**Grading Logic**:
- **Complete**: All tests pass AND segmentation passes (if enabled)
- **Partial**: All tests pass but segmentation fails (too low-level)
- **Incomplete**: Tests fail

**Handler**: `EiPLHandler` in `handlers/eipl/handler.py`

---

### MCQ (Multiple Choice Question)

**Status**: Implemented
**Type Identifier**: `mcq`
**Base Class**: `StaticProblem`
**Processing Model**: Synchronous (inline)

**Purpose**: Students select from predefined answer options. Simple knowledge check with deterministic grading.

**Key Fields**:
- `question_text` - The question shown to students
- `options` - JSON array of `{id, text, is_correct, explanation}`
- `allow_multiple` - Whether multiple selections are allowed
- `shuffle_options` - Randomize option order per attempt

**Pipeline**:
1. Student selects an option (or several, with `allow_multiple`)
2. Compare to correct answer(s)
3. Score: right minus wrong, `max(0, correct selected - wrong selected) / correct options`, as a whole percentage. 100 means exactly the correct options and nothing else, and only that passes. With one correct option the score is 100 or 0. With two correct options: one of them scores 50, both plus one wrong option 50, one plus one wrong option 0

This is a scoring formula, not a penalty for attempts: resubmitting is free. Submissions made before this formula keep the score they were stored with; a selection of every option then scored 100 without passing.

**Grading Logic**:
- **Complete**: Exactly the correct options selected
- **Partial**: Not an exact match, but more correct than wrong options selected
- **Incomplete**: No more correct than wrong options selected

**Showing the correct answer** (`ProblemSet.reveal_mcq_answers`, default on):

The problem set decides what a student sees after each submission, for every MCQ in it, so one MCQ can behave differently in two sets. Instructors change it in the problem-set editor.

| Setting | After a submission the student gets |
|---------|-------------------------------------|
| On | whether they are right, their score, the correct option(s) and the explanations |
| Off | whether they are right (correct or not yet correct), for the options they chose |

- It changes only what is shown. Grading, progress and attempts are the same: resubmitting is free and can earn full credit.
- It applies to earlier attempts too, as soon as it is changed.
- When off, the server leaves the answer out of the payload (`correct_option`, `correct_options`, `correct_answer` and `explanation` are absent). `correct_answer_revealed()` in `handlers/result_visibility.py` is the only reader of the setting; `MCQHandler` builds every result with it (submit response, completion event, submission history, last submission), in embeds as well.
- When off, a partial score is not sent either, because it says how much of the selection is right: every student payload has score 100 / `complete` for a passing answer and 0 / `incomplete` for any other (`submission_outcome_shown()` and `progress_shown()` in the same module). That covers the submit response, completion event, history, last submission, best score, the set's average score, and the score token of a PrairieLearn embed. The exact score is still stored, and staff see it. A person's own data export also contains it, because that is a copy of the stored data.
- An attempt follows the set it was made in, also when the history is requested without naming a set. A problem requested with no set (`GET /api/problems/<slug>/`) never carries the answer. An embed follows its own problem set, and an embed without one accepts no visitors.
- If the same MCQ is also in another public set with the setting on, students can see the answer there. The problem-set editor notes this and names the other set if the author owns it (admins see every name).
- Submission details for instructors and admins always include the answer.

**Handler**: `MCQHandler` in `handlers/mcq/handler.py`

---

### Prompt (Image-based EiPL)

**Status**: Implemented
**Type Identifier**: `prompt`
**Base Class**: `SpecProblem`
**Processing Model**: Asynchronous (Celery)

**Purpose**: Students see an image instead of code and describe what it represents. Same pipeline as EiPL otherwise.

**Key Fields**:
- All `SpecProblem` fields (reference_solution, function_signature, etc.)
- `reference_solution` is hidden until the student solves the problem (see Probeable Spec)
- `image_url` - URL of the problem image
- `image_alt_text` - Alt text for accessibility
- `SEGMENTATION_DEFAULT_ENABLED = False` - Segmentation off by default

**Pipeline**: Same as EiPL (reuses `execute_eipl_pipeline` task)

**Grading Logic**: Same as EiPL

**Handler**: `PromptHandler` in `handlers/prompt/handler.py`

---

### Refute (Find Counterexamples)

**Status**: Implemented
**Type Identifier**: `refute`
**Base Class**: `StaticProblem`
**Processing Model**: Synchronous (inline with restricted execution)

**Purpose**: Students find counterexamples that disprove a claim about a function. Tests understanding of edge cases and specifications.

**Key Fields**:
- `question_text` - The question shown to students (inherited from StaticProblem)
- `claim_text` - The false claim about the function (e.g., "f(x) always returns positive")
- `claim_predicate` - Python expression that's True when claim holds (e.g., `result > 0`)
- `reference_solution` - The actual function code to execute
- `function_signature` - Function signature for input parsing (e.g., `f(x: int) -> int`)
- `expected_counterexample` - Optional known counterexample for hints

**Pipeline**:
1. Display a function with a claim about its behavior
2. Student provides JSON input (e.g., `{"x": -5}`)
3. System executes function in a restricted sandbox (safe builtins only)
4. Claim predicate evaluated to determine if counterexample is valid

**Grading Logic**:
- **Complete**: Valid counterexample found (claim disproven)
- **Incomplete**: No valid counterexample

**Handler**: `RefuteHandler` in `handlers/refute/handler.py`

---

### Debug Fix (Fix Buggy Code)

**Status**: Implemented
**Type Identifier**: `debug_fix`
**Base Class**: `SpecProblem`
**Processing Model**: Asynchronous (Celery)

**Purpose**: Students fix bugs in given code. Tests debugging and code comprehension skills.

**Key Fields**:
- `reference_solution` - The correct implementation (hidden from student)
- `function_signature` - Function signature with type hints
- `buggy_code` - Code with intentional bug(s) for student to fix
- `bug_hints` - Progressive hints: `[{level: 1, text: "Check line 5"}, ...]`

**Pipeline**:
1. Display buggy code with failing test cases
2. Student modifies the code to fix the bug
3. Fixed code tested against all test cases in Docker

**Grading Logic**:
- **Complete**: All tests pass
- **Incomplete**: Any tests fail

**Handler**: `DebugFixHandler` in `handlers/debug_fix/handler.py`

---

### Probeable Code (Ask the Client -> Code)

**Status**: Implemented
**Type Identifier**: `probeable_code`
**Base Class**: `SpecProblem`
**Processing Model**: Asynchronous (Celery)

**Purpose**: The statement is a client's request that leaves things out. Students ask the client questions, then write the code. A question ("probe" in code, URLs and event names) is a function call; the answer is the value the reference solution returns.

**Key Fields**:
- `reference_solution` - The client: hidden from students, it answers their questions (the "oracle")
- `function_signature` - Function signature with type hints; always shown to students (see the note below)
- `probe_mode`, `max_probes`, `refill_seconds`, `cooldown_attempts`,
  `cooldown_refill`, `probe_first_reminder` - see [Probe modes](#probe-modes)
- `default_probe` - see [The default question](#the-default-question)

**Pipeline**:
1. Students ask about inputs and see the reference solution's output (sync API)
2. Questions are limited by `probe_mode`; submitting never is
3. Student writes the code
4. The code is checked for syntax when submitted
5. Implementation tested against hidden test cases in Docker

**Grading Logic**:
- **Complete**: Implementation passes all tests
- **Incomplete**: Implementation fails any tests

**Handler**: `ProbeableCodeHandler` in `handlers/probeable_code/handler.py`

---

### Probeable Spec (Ask the Client -> Specification)

**Status**: Implemented
**Type Identifier**: `probeable_spec`
**Base Class**: `SpecProblem`
**Processing Model**: Asynchronous (Celery)

**Purpose**: Like Probeable Code, but students write the specification in natural language.

**Key Fields**:
- `reference_solution` - The client: hidden from students, it answers their questions (the "oracle"). Never in the problem payload, segmentation on or off: segment analysis gets it as `segmentation.reference_code`, with the result of a submission that passed every test (`SegmentationAnalysis.reference_code`). Only EiPL (the code to explain) and Refute (the code whose claim is disproved) send it up front
- `function_signature` - Function signature with type hints; always shown to students (see the note below)
- `probe_mode`, `max_probes`, `refill_seconds`, `cooldown_attempts`,
  `cooldown_refill`, `probe_first_reminder` - see [Probe modes](#probe-modes)
- `default_probe` - see [The default question](#the-default-question)
- `segmentation_config` - Segmentation analysis settings
- `segmentation_threshold` - Max segments for high-level comprehension

**Pipeline**:
1. Same questions as Probeable Code (sync API)
2. Questions are limited by `probe_mode`; submitting never is
3. Instead of code, the student writes a specification
4. LLM generates code from it (reuses EiPL pipeline)
5. Generated code tested against hidden test cases

**Grading Logic**: Same as EiPL (tests + optional segmentation)
- **Complete**: All tests pass AND segmentation passes (if enabled)
- **Partial**: All tests pass but segmentation fails (too low-level)
- **Incomplete**: Tests fail

**Handler**: `ProbeableSpecHandler` in `handlers/probeable_spec/handler.py`

### Probe modes

Purplex is formative: every limit is on the questions, always refills, and
never touches a score or the Submit button. Decision of 2026-12-23. The author
picks the mode per problem; students always see the rule in the probe panel.

| Mode | Editor label | Rule | Settings |
|------|--------------|------|----------|
| `explore` (default) | Unlimited | no limit | none |
| `timed` | Timed refill | up to `max_probes`; one comes back every `refill_seconds` | `max_probes`, `refill_seconds` (10 to 1800) |
| `cooldown` | Submit to refill | `max_probes`; every `cooldown_attempts` graded submissions give `cooldown_refill` back | `max_probes`, `cooldown_attempts`, `cooldown_refill` |

- A question the client could not answer (an error, a timeout) is not charged.
- `block`, which never gave probes back, was removed. Stored problems were
  migrated to `explore`, and `block` sent by an old client or an import is
  saved as `explore`.
- Counters live in Redis for 7 days (`services/probe_service.py`). `timed` is a
  token bucket worked out from stored state and the clock, in one Lua script, so
  parallel requests cannot overspend. If Redis is down, probes are allowed.
- `GET /api/problems/<slug>/probe/status/` returns `mode`, `remaining`, `used`,
  `can_probe`, `message`, `reminder_due` and the settings of the mode; `timed`
  adds `seconds_to_next_probe` (null when full). The page counts down by itself.

`probe_first_reminder` (off by default): a student who submits without a new
answered question since their last submission gets one confirmation. It is
skipped while they have no questions left. The page sends `probe_reminder`
(`not_shown`, `accepted` or `declined`) with the submission; the server never
refuses because of it. A skipped reminder is recorded as `not_shown`, with
`probes_since_last_submission` 0. Asking the default question counts as asking
here, although that stored count leaves it out.

### The default question

The student's question box starts with one call already in it, so they see what
a question looks like (#170; every problem in Denny et al., ITiCSE 2025, has
one). It is, in this order:

1. `default_probe` (parameter name to value), which the author types in the
   editor as the arguments of a call. It is checked against the signature and
   the language on every save.
2. The inputs of the first test case marked `is_sample` that is not hidden, if
   they fit the signature. (Saving in the editor clears `is_sample`, issue #322,
   so until that is fixed a problem saved there has no such test case.)
3. Nothing: the box is empty.

- Nothing is asked until the student asks it. `probe_config.default_input` holds
  only the inputs. That does not make the answer secret: the student payload has
  every test case that is not hidden, expected output included (`test_cases`),
  so the answer to a question taken from a sample test case is in it.
- Asking it is free: it is not charged in any mode, and the page says so when
  there is a limit. The server answers it with no question left. So does the
  page while it is in the box, but once the limit is used up the box is locked,
  so a student who replaced it cannot type it again until a question comes back.
- It is filled in only while the student has no questions in their history
  (kept 7 days).
- Choose a call whose answer fits every reading of the statement, so that it
  gives nothing away.

### What is recorded about probes

| Where | What | Consent |
|-------|------|---------|
| `ActivityEvent` `probe.execute`, `payload.rules` (schema_version 2) | the mode and its settings when the question was asked | operational: the reminder counts these events |
| `ActivityEvent` `probe.execute`, `payload.is_default` | whether it was the default question; absent on older events | operational |
| `Submission.probe_context` | the mode, its settings and `probe_first_reminder` when submitted | none: author configuration |
| `Submission.probe_context`: `probes_since_last_submission`, `reminder` | what the student did; the count leaves out the default question | only with `BEHAVIORAL_TRACKING` |

`probe.execute` events are stored for every student because the feature needs
them. The per-course research export includes only students with
`BEHAVIORAL_TRACKING` consent: see
[PROBE_RESEARCH_EXPORT.md](../reference/PROBE_RESEARCH_EXPORT.md). Since
schema_version 3 the event's `course` is the course the question was asked in,
and empty when it was asked outside any course.

### Writing a client's request

The papers present these problems as a vague client whose request has to be
clarified, not as a black box to reverse-engineer (Denny et al., ITiCSE 2025,
Section 3; Kumar et al., ACE 2026, Section 5.1).

- Leave out decisions a client would have to make: edge cases, ties, empty or
  invalid input, order, rounding. "Return the smallest even number" says nothing
  about a list without one.
- The signature is always shown, so names and types give nothing away that you
  meant to hide.
- A student must be able to settle each open point with a question: check that
  some input shows the difference, and cover it with a test case.

### Probeable problems always show the signature

Students see the full signature, types included, in Probeable Code and Probeable
Spec, in every language (decision of 2026-12-23). The papers these types follow
always give the argument types (Pawagi & Kumar, ICER 2024; Denny et al., ITiCSE
2025; Kumar et al., ACE 2026; Tang et al., ACE 2026), and the C studies show the
full header. In Java and C nobody can write code that compiles, or a valid probe,
without the types.

The former instructor option `show_function_signature` is retired: problems that
stored it as off show the signature, and the API ignores the key. The database
column is kept but nothing reads it.

---

## Planned Types

### Short Answer

**Status**: Planned
**Type Identifier**: `short_answer`
**Base Class**: `StaticProblem`

**Purpose**: Free-text short answer questions with AI-assisted grading.

---

## Handler Interface

All problem types implement the `ActivityHandler` interface:

```python
class ActivityHandler(ABC):
    @property
    @abstractmethod
    def type_name(self) -> str:
        """Unique identifier for this activity type."""

    # ─── Input Validation ───────────────────────────────────────
    @abstractmethod
    def validate_input(self, raw_input: str, problem: 'Problem') -> ValidationResult:
        """Validate user input before submission processing."""

    # ─── Submission Processing ──────────────────────────────────
    @abstractmethod
    def process_submission(
        self, submission: 'Submission', raw_input: str, problem: 'Problem'
    ) -> ProcessingResult:
        """Process the submission. Main type-specific logic."""

    @abstractmethod
    def submit(
        self,
        submission: 'Submission',
        raw_input: str,
        problem: 'Problem',
        context: Dict[str, Any]
    ) -> SubmissionOutcome:
        """Execute full submission lifecycle (sync or async)."""

    # ─── Grading ────────────────────────────────────────────────
    @abstractmethod
    def calculate_grade(self, submission: 'Submission') -> str:
        """Calculate grade: 'complete', 'partial', or 'incomplete'."""

    @abstractmethod
    def is_correct(self, submission: 'Submission') -> bool:
        """Determine if submission meets correctness criteria."""

    @abstractmethod
    def evaluate_completion(self, submission: 'Submission', problem: 'Problem') -> str:
        """Evaluate completion status for progress tracking."""

    # ─── Data Extraction ────────────────────────────────────────
    @abstractmethod
    def extract_variations(self, submission: 'Submission') -> List[str]:
        """Extract code variations from a submission."""

    @abstractmethod
    def extract_test_results(
        self, submission: 'Submission', problem: 'Problem', *, show_hidden: bool = False
    ) -> List[Dict[str, Any]]:
        """Extract test results in frontend-compatible format."""

    @abstractmethod
    def count_variations(self, submission: 'Submission') -> int:
        """Count total variations for a submission."""

    @abstractmethod
    def count_passing_variations(self, submission: 'Submission') -> int:
        """Count variations that pass all tests."""

    # ─── API Configuration ──────────────────────────────────────
    @abstractmethod
    def get_problem_config(self, problem: 'Problem') -> Dict[str, Any]:
        """Return frontend rendering configuration."""

    @abstractmethod
    def serialize_result(
        self, submission: 'Submission', *, show_hidden: bool = False
    ) -> Dict[str, Any]:
        """Serialize submission result for API response."""

    @abstractmethod
    def get_admin_config(self) -> Dict[str, Any]:
        """Return admin UI configuration."""
```

## Hidden Tests

A test case marked `is_hidden` never reaches students, only a count of how many passed (`hidden_tests: {"passed", "total"}`, shown as "3 of 5 hidden tests passed"). Course instructors, TAs, admins and the problem's author see every row (`CourseService.sees_hidden_tests`). The course must contain the submission's problem set: the client names the course, and staff of one course are students in the others. A submission that names a course without the problem set is refused.

- Results are stored in full and redacted when they are read, in `handlers/student_tests.py`. Every channel builds its rows there: the live result, submission history, last submission, and embeds. Handlers redact unless they are passed `show_hidden=True`.
- Python and Java run all tests in one process, so when a run stops early its output ends up on rows of other tests and may hold a hidden input. Such rows are stored with `error_type="runtime_error"`, and with hidden tests present students see "The run stopped before all tests finished." instead. If Python code did not load (a syntax error, an undefined name at module level), they see that traceback, without anything else the code printed. C runs each test in its own process, so its output stays on its own row.
- Probeable types lock their visible tests after the first visible failure; hidden tests are not part of that ladder.
- `tests/unit/test_hidden_test_architecture.py` fails when another module reads a stored test's values, serializes them, or asks for hidden tests. Its docstring lists what it cannot see.

Not covered:

- Code written to leak its own inputs. All Python and Java tests share a process, so code can keep what it was called with and return it from a later visible test, or put it in an exit message that looks like a load error (`raise SystemExit("Traceback...")`), without a wrong return value.
- Where the visible rows stop: if a run ends early, the first row without a result shows roughly where a hidden test sits in the order.

## Adding New Types

See [NEW_PROBLEM_TYPE_GUIDE.md](../development/NEW_PROBLEM_TYPE_GUIDE.md) for step-by-step instructions on implementing new problem types.

## Processing Models

### Synchronous (Inline)

Used by: MCQ, Refute

- Processing completes during HTTP request
- `SubmissionOutcome.complete = True`
- Result returned immediately
- For Refute: One `OracleService.call` for the function, then the claim predicate with safe builtins

### Asynchronous (Celery)

Used by: EiPL, Prompt, Debug Fix, Probeable Code, Probeable Spec

- Processing queued to Celery worker
- `SubmissionOutcome.complete = False`
- `SubmissionOutcome.task_id` returned for polling
- Frontend uses SSE or polling for updates
- Required for: LLM calls, Docker code execution, segmentation analysis
