# PrairieLearn embeds

A PrairieLearn question can show one Purplex problem in an iframe and give
credit for it. Unlike the anonymous demo ([EMBED.md](EMBED.md)), the student
is **identified** (their PrairieLearn `uid`), their work is kept under their
own Purplex account, and the score reaches PrairieLearn as a **signed score
token** that the question's server-side `grade()` verifies.

Status: built on both sides. The PrairieLearn element `pl-purplex` and an
example course to copy are in
[`integrations/prairielearn/example-course/`](../../integrations/prairielearn/example-course/);
an end-to-end test runs them in the official PrairieLearn image
([Testing](#testing)). Off unless both `DEMO_EMBED_ENABLED` and
`PRAIRIELEARN_EMBED_ENABLED` are `true`.

> **Auto-grade is on by default.** As soon as Purplex reports a score, the
> question saves and grades itself (PrairieLearn's Save and Save & Grade
> buttons are hidden). Every auto-grade is a graded submission: **on an
> assessment with limited attempts it spends an attempt as soon as Purplex
> reports any score**, including a low one. To change that, write
> `auto-grade-on="full"` on the element (only a full score is submitted by
> itself; a lower one brings the buttons back) or `auto-grade="false"`
> (the student presses Save & Grade). See [Auto-grade](#auto-grade).

- [What PrairieLearn gives question code](#what-prairielearn-gives-question-code)
- [How it works](#how-it-works)
- [Protocol](#protocol)
- [The element](#the-element)
- [Auto-grade](#auto-grade)
- [What a student sees](#what-a-student-sees)
- [Threat model](#threat-model)
- [Accounts, consent and research export](#accounts-consent-and-research-export)
- [Queue and limits](#queue-and-limits)
- [Setting up](#setting-up)
  - [Adding the element to your own course repository](#adding-the-element-to-your-own-course-repository)
- [Rotating and revoking keys](#rotating-and-revoking-keys)
- [Checklist for a real PrairieLearn course](#checklist-for-a-real-prairielearn-course)
- [Testing](#testing)
- [Known gaps](#known-gaps)

---

## What PrairieLearn gives question code

From the PrairieLearn documentation
([question `server.py`](https://docs.prairielearn.com/question/server/),
[element developer guide](https://docs.prairielearn.com/devElements/),
read 2026-12-19), **checked in a running PrairieLearn** (#227): the official
image `prairielearn/prairielearn` pulled 2026-12-19 (digest pinned in
`e2e/prairielearn/prairielearn.sh`), local development mode, a course
element printing what it received, a student signed in with the
development login.

- **Student:** `data["options"]["user"]["uid"]` (`uin` and `name` may be
  `None`). Observed in a course element's `render()` (question, submission
  and answer panels) **and** `grade()`:
  `{"uid": "ada@example.edu", "uin": null, "name": "Ada Student"}`.
  Given only when the course has opted in (a course owner ticks "Allow
  questions to access user identity" on the course settings page; locally
  `"questionsReceiveUserData": true` under `"options"` in `infoCourse.json`,
  read in development mode only) **and** the question is not shared
  publicly or imported through a sharing set (documented, not tried).
  Group assessments get `None` (documented): they cannot use this element.
- **It is the variant's owner, not the viewer.** Observed: the course owner
  opening a student's open variant gets the *student's* uid, with
  `data["editable"]` **true**; PrairieLearn then shows no Save buttons and
  says staff may not submit. `render()` cannot tell the viewer apart (see
  [The element](#the-element) for what it does about it).
- **Variant:** `data["variant_seed"]`, an integer, present in `render()` and
  `grade()`; a new variant of the same question got a new seed.
  `data["options"]["variant_id"]` exists in `render()` but **not** in
  `grade()` (observed `None` there), so the element binds tokens to the
  seed. No question, course instance or assessment id is given; the
  launch's `question`, `course_instance` and `assessment` fields hold what
  the question author writes on the element (they may be empty).
- The element's own directory is first on `sys.path` and the working
  directory, so it imports the protocol copy next to it. `element_html`
  reaches `prepare()` as `bytes` in this version.
- Stable across sessions: the uid is the PrairieLearn login name, so the
  same student maps to the same Purplex account each time (the mapping is
  tested in `tests/integration/test_embed_prairielearn.py`; repeated logins
  of one student were not tried in the container). PrairieLearn's hosted service and a
  self-hosted server run the same code; on the hosted service only the
  course settings switch applies (`questionsReceiveUserData` in
  `infoCourse.json` is ignored outside development mode, documented). Not
  tried on a hosted course.

## How it works

```
PrairieLearn server (element render())          student's browser                         Purplex
--------------------------------------          -----------------                         -------
signs launch L = {uid, variant, embed,  ──HTML──▶ PL page with iframe
  question, nonce, iat, exp} with the                /embed/<public_id>/  ──GET──────────▶ page (+ <meta mode=pl>),
  integration key                                                                          CSP frame-ancestors =
                                                                                           integration origins
                                                 iframe ──SPLICE.getState──▶ PL page
                                                 PL page ──purplex.launch {L}──▶ iframe
                                                 iframe ──POST /api/embed/session/ {public_id, launch: L}──▶ verify L,
                                                                                           record nonce (single use),
                                                                                           account for (integration, uid),
                                                                                           embed token (2 h, memory only)
                                                 consent screen ──POST /api/embed/consent/──▶ ConsentService
                                                 submit ──▶ graded (default queue)
                                                 iframe ──POST /api/embed/score/ {submission_id}──▶ score token S
                                                                                           (HMAC, bound to L)
                                                 iframe ──SPLICE.reportScoreAndState {score, score_token: S}──▶ PL page
                                                 PL page puts S in a hidden input and presses Save & Grade
                                                 (auto-grade, the default) or the student does
grade(): verify S with the key, uid and  ◀──submitted answers──
  variant PrairieLearn itself knows;
  score = S.score / 100
```

## Protocol

The reference implementation is `purplex/embed/pl_protocol.py`: Python
standard library only, **no Purplex import** (a unit test enforces it), so
the element carries a verbatim copy. Both sides must pass the shared vectors
in `purplex/embed/pl_protocol_vectors.json` (`tests/unit/test_pl_protocol.py`
runs them here; the element's own tests must run the same file). Its
docstring is the normative byte format; in short:

```
token = prefix "." base64url(json) "." base64url(HMAC-SHA256(key, prefix "." body))
prefix: "pxl1" launch, "pxs1" score          base64url without padding, canonical only
json:   sort_keys=True, separators=(",", ":"), ensure_ascii=True
key:    HMAC-SHA256(UTF-8(shared secret), label)
label:  b"purplex.pl.launch.v1" / b"purplex.pl.score.v1"
```

The verifier computes the MAC over the bytes it received (no re-serialising)
and compares in constant time. Separate labels make a launch useless as a
score token and the reverse, under the same secret.

| Launch claim | Meaning |
|---|---|
| `v` | 1 |
| `kid` | key id (picks the shared secret) |
| `embed` | Purplex embed `public_id` |
| `uid` | `data["options"]["user"]["uid"]` (required, ≤ 255 characters) |
| `variant` | `str(data["variant_seed"])` (required) |
| `question`, `course_instance`, `assessment` | author-configured strings, may be empty |
| `nonce` | 16-64 URL-safe characters, fresh per render (128 random bits) |
| `iat`, `exp` | Unix seconds; `exp - iat` ≤ 600 (element default 300) |

Score claims: `v`, `kid`, the six identity fields and `nonce` copied from the
verified launch, `submission` (Purplex submission id), `score` (integer
0..100), `iat`.

**Purplex, on a launch** (`prairielearn_service.start_session`): the `kid`
must be an active key of the embed's own active integration; the MAC must
verify; `v`, field types and lengths must be right; `iat` ≤ now + 60 s,
now < `exp` + 60 s, `exp - iat` ≤ 600 s; `embed` must be this embed; the
nonce must never have been used (unique column on `PrairieLearnLaunch`, so
a launch opens at most one session, even across app servers and Redis
evictions). Any failure: 403 `invalid_launch`, no account, no session, no
anonymous fallback. The log line names a fixed reason code only.

**Purplex, on a score token** (`POST /api/embed/score/`): only for a
PrairieLearn visitor token whose launch, key and integration are still
active; only for a **completed** submission of that visitor, on the embed's
problem, made **in this launch**: the submit view records the launch each
PrairieLearn submission is made in (`PrairieLearnSubmission`), so work done
in another embed (another problem set or assessment showing the same
problem), in another variant, or in an earlier page view earns no token for
this one; signed with the launch's key. The score is the one the student is
shown: for an MCQ in a problem set with `reveal_mcq_answers` off it is 100 or
0, never partial, because the token passes through the student's browser.

## The element

`integrations/prairielearn/example-course/elements/pl-purplex/` (copy the
whole directory into the course's `elements/`):

| File | What it is |
|---|---|
| `pl-purplex.py` | Controller: `prepare()`, `render()`, `parse()`, `grade()`. Python standard library only. |
| `purplex_pl_protocol.py` | Verbatim copy of `purplex/embed/pl_protocol.py` (a unit test checks byte equality and runs the shared vectors on it). |
| `pl-purplex.js` | Browser side: answers `SPLICE.getState`, hands over the launch, catches the score token, auto-grades, says what is happening while it does, grows the frame. |
| `pl-purplex.css` | Hides PrairieLearn's Save buttons while auto-grade is on; the short highlight of a saved result. |
| `info.json` | Dependencies (the script and the style sheet). The frame is styled with Bootstrap classes PrairieLearn already loads. |

```html
<pl-purplex embed="PUBLIC_ID" question="my-question"></pl-purplex>
```

| Attribute | Default | Meaning |
|---|---|---|
| `embed` | required | The Purplex embed's public id. |
| `question` | `""` | Label signed into the launch and checked in `grade()`. Give each question that uses the same embed its own label. |
| `course-instance`, `assessment` | `""` | Labels signed into the launch and checked in `grade()`, like `question`. |
| `answers-name` | `purplex` | Name of the submitted answer. |
| `weight` | 1 | Weight of the element's score. |
| `height` | 600 | Frame height in px to start with (320..2000). The frame grows, up to 2000, when the problem needs more (`lti.frameResize`); it never shrinks. |
| `auto-grade` | `true` | Save and grade the question as soon as Purplex reports a score, with PrairieLearn's Save and Save & Grade buttons hidden. `false`: the student presses Save & Grade. Spends an attempt per report: see [Auto-grade](#auto-grade). |
| `auto-grade-on` | `any` | `any`: auto-grade any reported score. `full`: only a full score (1.0); a lower score brings the buttons back so the student can record it or keep working. |

The secret and the Purplex address are **not** attributes. They live in
`serverFilesCourse/purplex/config.json` (template: `config.example.json`
next to it), which PrairieLearn reads on the server and never sends to a
browser:

```json
{"origin": "https://purplex.example.edu",
 "kid": "<key id new launches use>",
 "keys": {"<key id>": "<secret>", "<old key id>": "<old secret>"}}
```

What each function does:

- `prepare()`: checks the attributes (unknown attribute, missing or malformed
  `embed`, bad `weight`/`height`/`answers-name`, `auto-grade` not a boolean
  (`true`/`false`, also `t`/`f`, `1`/`0`, `yes`/`no`, `on`/`off`, any case),
  `auto-grade-on` not `any` or `full` are errors for the author).
- `render()`, question panel: no user data → an error box saying so, no
  frame; config missing or malformed (origin not `scheme://host[:port]`,
  `kid` not in `keys`, a secret shorter than 32 characters) → "Purplex is
  not set up for this course", no frame; `editable` false → "This question
  is closed", no frame and no launch. Otherwise it signs a launch (fresh
  nonce, 300 s) for `data["options"]["user"]["uid"]` and
  `str(data["variant_seed"])` with key `kid`, and renders the iframe
  `<origin>/embed/<embed>/` (`referrerpolicy="origin"`), the launch in a
  `data-launch` attribute, and a hidden input holding the last submitted
  token of this variant, if any (so pressing Save & Grade again without new
  work keeps the score instead of erasing it). With auto-grade on, the
  element's root carries `data-auto-grade="any"` or `"full"`; the text
  under the frame is the manual one until the script takes over.
- `pl-purplex.js`: one `message` listener, installed when the script loads
  (in the page head, before any frame can talk). A message counts only if
  `event.source` is that element's iframe **and** `event.origin` is the
  configured origin. `SPLICE.getState` → `SPLICE.getState.response` (state
  `null`) and, once per page, `{subject: "purplex.launch", launch}`, both
  posted to the configured origin only. The launch is handed over **only if
  the page has a Save or Save & Grade button** in the element's form:
  PrairieLearn renders a student's open variant for course staff with the
  student as the user and `editable` true (observed), and this keeps staff
  who look at it from opening a Purplex session as that student.
  `SPLICE.reportScoreAndState` with a well-formed `score_token` → the token
  goes into the hidden input and the status line says
  "Purplex result received: N%. Press Save & Grade to record it." (with
  `auto-grade="false"`), or the script auto-grades ([Auto-grade](#auto-grade)).
- `parse()`: an empty or missing token is a **format error** ("No Purplex
  result yet…"): no grade, no attempt used.
- `grade()`: `verify_score(token, keys, embed=<attribute>,
  uid=data["options"]["user"]["uid"], variant=str(data["variant_seed"]),
  question=<attribute>, course_instance=<attribute>,
  assessment=<attribute>)`, all from PrairieLearn and the question source,
  never from the submitted answers; any key in `keys` is accepted (rotation).
  Success: score `claims["score"] / 100`, feedback "Purplex score: N%."
  Failure, score 0 with one of: "This is not a genuine Purplex result…"
  (bad signature, unknown key, malformed, a launch token, wrong version),
  "This Purplex result was earned by another student, in another variant or
  for another question…" (`mismatch`, also for another course instance or
  assessment), "This Purplex result is too old to
  count…" (older than 24 h).

  The recorded score is the smallest number at or above N/100 that
  PrairieLearn shows as N%: it shows `floor(score * 100)`, and 0.57 * 100 is
  a little under 57. (With a `weight` other than 1 PrairieLearn's own
  weighted average can still round a badge down by one.)

The example course (`integrations/prairielearn/example-course/`) has one
homework with five questions: a Debug-fix problem four ways
(`purplex-debug-fix` with the default auto-grade, `purplex-debug-fix-manual`
with `auto-grade="false"`, `purplex-debug-fix-full` with
`auto-grade-on="full"`, `purplex-debug-fix-one-variant` with
`"singleVariant": true` in its `info.json`, which stays open after a graded
submission, see [After the reload](#after-the-reload); one embed, a
`question` label each) and an EiPL problem (`purplex-eipl`, which asks for AI consent), self-enrolment on, and
`questionsReceiveUserData` for development mode. Its questions name the
embeds `example-debug-fix` and `example-eipl`; replace them with your own
public ids.

## Auto-grade

On by default. What `pl-purplex.js` does with `auto-grade` on:

- **On page load** it hides PrairieLearn's Save and Save & Grade buttons
  (a class from `pl-purplex.css` on those two buttons only; nothing is
  removed) and says "Your Purplex result is recorded here automatically."
  ("A full Purplex score is recorded here automatically." with `full`), but
  only where it can take over: the question form has a Save & Grade button
  and **no answer input other than this element's** (PrairieLearn's own
  fields start with `__`), and only one `pl-purplex`. Otherwise it hides
  nothing and the page is the manual flow. Pages without Save buttons
  (closed questions, staff viewing a student's variant) are left alone.
  The buttons may show for a moment before the script hides them.
- **When a score token arrives** (from the element's own iframe and the
  Purplex origin, well-formed, the existing checks) it writes the token
  into the hidden input, covers the frame with "Saving your score to
  PrairieLearn…" for at least `SAVING_MIN_MS` (one constant in
  `pl-purplex.js`, 1000 ms), then presses PrairieLearn's own button:
  `form.requestSubmit(gradeButton)` (falling back to `gradeButton.click()`
  where `requestSubmit` is missing), so PrairieLearn's own submit handler,
  CSRF token and variant fields are used. It never builds a request.
- **At most once per page.** The submit reloads the page, and tokens that
  arrive while it is submitting are ignored. On the reloaded page a new
  Purplex submission is auto-graded again as long as PrairieLearn still
  offers Save & Grade (for example an assessment with several attempts per
  variant); a token for the Purplex submission the page was rendered with
  is never submitted again. PrairieLearn's homework default (one graded
  submission per variant) closes the variant after the first; set
  `"singleVariant": true` in the question's `info.json` to let students keep
  submitting.
- **`auto-grade-on="full"`**: only a score of exactly 1.0 is submitted. A
  lower score is written into the hidden input and the buttons come back
  with "Purplex result received: N%. Press Save & Grade to record this
  score, or improve it in the frame: a full score is recorded
  automatically." A later full score on the same page is still submitted
  by itself.
- **Never stranded.** If the Save & Grade button is missing or disabled
  when the token arrives, another answer input has appeared, the submit is
  cancelled or has not started within 5 s, or anything throws, the buttons
  come back (with PrairieLearn's "submitting" state undone if the page did
  not leave) and the element says "Purplex result received: N%. Press Save &
  Grade to record your score." From then on that page is the manual flow.
  A submit that did not leave the page also shows an error above the frame
  with **Try again**. One that left but that PrairieLearn has not answered
  within 30 s (`ANSWER_MS`) may have been recorded, so it is never sent again:
  the error offers **Reload to check**, and the reloaded page says whether the
  score is there.
- **Staff**: the instructor's question preview auto-grades like a student
  page (it has Save & Grade). Staff viewing a student's open variant get no
  Save buttons, no launch and nothing hidden.

Limits:

- **Attempts.** Each auto-grade is a graded submission and spends an
  attempt the moment Purplex reports a score, a low one included. Where
  attempts are limited (exams, homework with few attempts per variant), use
  `auto-grade-on="full"` or `auto-grade="false"`.
- **PrairieLearn page markup.** The script finds `form.question-form` (the
  element's own `form`), the buttons `button[name="__action"][value="grade"]`
  and `[value="save"]`, and undoes PrairieLearn's `disable-on-submit`
  clone-and-hide when a submit did not happen. That is PrairieLearn's page,
  not an API: verified against `prairielearn/prairielearn@sha256:cc44dfe475e9bf9d383d47ee0897711c4d1d41006de2354fbef11fc14fc09774`
  (pulled 2026-12-19, pinned in `e2e/prairielearn/prairielearn.sh`); it may
  need updating when PrairieLearn changes its question page. When the
  button is not found the fallback leaves the manual flow working.
- **One input per question.** A question with any other answer input, or a
  second `pl-purplex`, is never auto-graded (submitting would grade the rest
  half-finished). Detection is by the form's named inputs at load and again
  when the token arrives; an element that adds its inputs later, or keeps
  its answer outside the form, is not seen.
- **A closed variant shows no frame.** When the graded submission closes
  the variant, the reloaded page has no Purplex frame, so there is nothing to
  show again; PrairieLearn's submission panel ("Purplex score: N%.") remains.

### After the reload

Recording a score reloads the PrairieLearn page, and the frame starts over
with a new launch. So that the student still sees what they did:

- The embed asks Purplex for the student's last submission
  (`GET /api/embed/last-submission/`) and shows its answer in the input and
  its result in the results pane. Purplex answers with the newest **graded**
  submission of the same student, embed, variant, question, course instance
  and assessment, made through the embed, or null. It is built by the code
  that built the result the first time, so locked probeable tests, a withheld
  reference solution and withheld MCQ answers stay withheld. It carries no
  score token and reports nothing to PrairieLearn. The problem shows first;
  the submission is put in when it arrives, unless the student has started.
- What a Refute function returned is not stored with the submission. It is
  kept in Redis for 7 days (`refute:outcome:<submission id>`); only without
  that entry does the reference function run again. The endpoint allows a
  student 60 requests a minute; over that it still answers but runs nothing.
  When there is no outcome to show (limit, busy or failed run, or a run that
  disagrees with the stored verdict) the student gets their answer back
  without it.
- The page is scrolled to the frame. When PrairieLearn itself rendered the
  page with that submission's accepted score, "Saved to PrairieLearn: N%."
  shows above the frame and the frame's outline pulses once (no motion with
  `prefers-reduced-motion`). A page opened any other way does neither: a note
  in `sessionStorage`, read once, tells them apart. It decides only the
  scrolling and that line, never a score.
- When the frame shows a submission PrairieLearn has no score for (the page
  was left while saving, or Save & Grade was not pressed), the element says
  "This result is not recorded in PrairieLearn. Submit again in the frame to
  record it." The embed names the submission it shows in `submission_id` of
  its `loaded` event, and the element compares it with the one PrairieLearn
  rendered the page with. No token is issued for the old submission.

## What a student sees

With `auto-grade="false"` (with auto-grade on, the default, there are no
Save buttons; step 1 says "Your Purplex result is recorded here
automatically." and steps 3 and 4 happen without a click):

1. The question page with the problem in a frame and, below it, "Work on the
   problem in the frame. When Purplex shows your result, press Save & Grade
   to record it here."
2. In the frame, on first use: "Before you start: Your answers and scores
   are recorded under your PrairieLearn account…", an optional research
   checkbox and, for AI-graded problems, a required AI processing checkbox;
   then the problem. No Purplex sign-in.
3. After submitting in the frame: Purplex's own result, and below the frame
   "Purplex result received: 100%. Press Save & Grade to record it."
4. After Save & Grade: PrairieLearn's submission panel with "Purplex score:
   100%." and the score badge. PrairieLearn's homework allows one graded
   submission per variant by default; "Try a new variant" opens a new frame
   with a new launch, and the earlier token no longer counts there.

## Threat model

| Threat | Mitigation |
|---|---|
| Browser or host page forges a score | Score tokens are HMACs under a key only Purplex and the PrairieLearn server hold; the browser only relays them. |
| Student replays a token earned by another student, in another variant or question | `grade()` checks `uid`, `variant`, `embed`, `question`, `course_instance` and `assessment` against PrairieLearn's own values and the element's attributes (`mismatch`). |
| Work done in one embed or variant claimed for another (same student, same problem: say homework and an exam in one integration) | Purplex issues a score token only for a submission made in the token's own launch (`PrairieLearnSubmission`, recorded by the submit view). |
| Student re-submits their own earlier token in the same variant | Accepted by design: it is a score that student earned in that variant. `grade()` may also refuse tokens older than `max_age` (default 24 h). |
| Someone forges a launch to act as another student | Launches are HMACs under the integration key; any change to any field breaks the MAC (tested field by field). |
| A copied launch is replayed (shoulder-surfed, from logs, from history) | Single-use nonce (database unique constraint), lifetime ≤ 10 min (5 by default), and the legitimate iframe uses it within a second of loading. |
| Launch or token leaks through URLs (Referer, server and proxy logs, history) | The launch travels from the PL page to the iframe by `postMessage` and to Purplex in a POST body; the embed token in an `Authorization` header; neither ever in a URL. The iframe `src` carries only the public embed id. |
| Long-lived credential stolen from the browser | The embed token lives in page memory only (not `sessionStorage` for PrairieLearn), for at most 2 h, and dies with its key, integration or embed. No cookies. |
| Score token read by another page | After the launch the iframe posts only to the origin that sent it; CSP `frame-ancestors` admits only the integration's origins. |
| A launch made for one embed used on another embed of the same integration | `embed` claim must equal the page's embed. |
| A key of integration A used for integration B's embeds | The `kid` must belong to the embed's own integration. |
| Database dump | Shared secrets are stored in plain text (they must be, to compute HMACs). After a suspected dump, rotate every key (below). |
| Secret shown in the admin | Shown once, on the page right after the key is created (`no-store`); never on the change or list pages, never in a message or cookie. |
| Score message posted from the PrairieLearn page itself (console, another script) | The element's script takes messages only from its own iframe's window and the Purplex origin (E2E: ignored). A message posted from the Purplex frame's own console passes that check, but the token it carries is still checked by `grade()` (E2E: a token signed with a guessed secret is relayed and scores 0). |
| Secret read by students | It lives in `serverFilesCourse/`, which PrairieLearn reads on the server only; never in question HTML, `clientFiles*` or `data["params"]` (unit test: the rendered page never contains it). |
| Secret read by course staff | Anyone who can read the course repository (or `serverFilesCourse` in PrairieLearn's file editor) can read the secret and mint scores for any student of that integration. Keep `config.json` out of public repositories (the example course's `.gitignore` excludes it) and rotate the key when staff with repository access leave. Score tokens are signed by Purplex only, but the same secret signs launches, so a holder can also act as any student in Purplex. |
| Staff viewing a student's open variant act as that student | PrairieLearn gives `render()` the variant owner's uid even when staff view it, with `editable` true (observed). The element's script hands the launch over only where the page can submit (E2E: staff get "Open this problem from its PrairieLearn page."). A staff member can still copy the launch out of the page source within its 5 minutes; that is a deliberate act by someone the course already trusts with student data, and is recorded as a launch. |
| Auto-grade submits for the student | Nothing about trust changes: the script only presses the Save & Grade button the student would press, with the token they would submit, through PrairieLearn's own form; `grade()` still verifies the token (E2E: a token signed with a guessed secret is auto-submitted and scores 0). Cost: on assessments with limited attempts an auto-grade spends an attempt as soon as Purplex reports (hence `auto-grade-on="full"` and `auto-grade="false"`). |
| Student submits a token after the assessment closes | PrairieLearn itself refuses submissions to a closed question; `render()` signs no launch when `editable` is false. |

## Accounts, consent and research export

- One Purplex user per PrairieLearn `uid` **per integration**
  (`PrairieLearnAccount`, unique on integration + uid), created on the first
  verified launch: `account_kind="pl"`, no password, no Firebase account,
  placeholder email `<uuid>@pl.invalid`, `firebase_uid="pl:<uuid>"`. Never
  merged with any Firebase account, even one with the same email. The same
  `uid` in two integrations is two accounts.
- The session request may carry `language` (the embed page's `?lang=` or
  the browser's language, `en` or `es`; anything else is a 400 before the
  launch is used). It only seeds a **new** account's `language_preference`;
  a returning student keeps the preference they have.
- Every verified launch is recorded (`PrairieLearnLaunch`: account, embed,
  key, nonce, variant, question, course instance, assessment, time).
- **Consent inside the embed**, the same choices the main app offers, with
  its wording: AI processing (asked only when the problem sends answers to
  the AI service, and required to continue there) and research use
  (optional; leaving it unticked records a refusal and blocks nothing). Each
  answer is an append-only `UserConsent` record via `ConsentService`
  (`in_app`): a grant, or a `granted=False` record for a refusal. A student
  who has answered is not asked again (`GET /api/embed/consent/`).
- **Research export**: PrairieLearn accounts are not demo accounts, so they
  are exported exactly when their latest `RESEARCH_USE` record is a grant
  (`ConsentRepository.research_exportable_user_ids`), like every other user.
  Demo visitors stay excluded.
- PrairieLearn accounts are **not** purged by the demo purge. Deleting one
  (Django admin, or the normal account deletion) removes its account row and
  launches with the user; Firebase is not called for them.

## Queue and limits

Identified, credit-bearing work is treated like an enrolled student's, not
like the anonymous demo:

- submissions go to the **default** Celery queue and the main sandbox pool;
  probes and Refute checks use the students' oracle slots, never the demo
  pool or `celery-demo`;
- **no demo caps** (sessions, submissions, probes, daily caps), no demo queue
  guard, no `DEMO_MAX_INPUT_BYTES`; the normal per-user rate limit
  (50 submissions a minute) applies;
- result streams last `SSE_MAX_STREAM_SECONDS`, not the demo's 600 s;
- what still applies to every embed token: the deny-by-default scope gate
  (`purplex/embed/scope.py`; the endpoints `embed_score` and
  `embed_last_submission` refuse any non-PrairieLearn token) and its 16 KB request body limit.

Why: the plan reserves `celery-demo`/`dind-demo` and the demo caps for
anonymous internet traffic; PrairieLearn students are known, signed in by
their course, and must not lose credit because an anonymous visitor used up
a daily cap.

## Setting up

Django admin (`/django-admin/embed/`):

1. **PrairieLearn integrations → Add**: a name, and the origins of the
   PrairieLearn pages that will frame the embeds, one per line
   (`https://us.prairielearn.com`; `http://` only for `localhost` /
   `127.0.0.1`). These become the embeds' CSP `frame-ancestors`.
2. **PrairieLearn keys → Add**: pick the integration. The next page shows
   the key id and the secret **once**; give both to the course (secret into
   `serverFilesCourse/`).
3. **Embeds → Add**: mode `PrairieLearn`, the integration, the problem, and
   a problem set containing it (submissions are recorded under it; use one
   linked to no course).
4. `PRAIRIELEARN_EMBED_ENABLED=true` (and `DEMO_EMBED_ENABLED=true`).

### Adding the element to your own course repository

For an instructor with an existing PrairieLearn course. PrairieLearn reads a
course only from its Git repository (edit, push, then **Sync**), so
everything below goes into that repository.

You need:

- the **Editor** or **Owner** role in the course (to sync), and a course
  **Owner** for step 4;
- a **private** course repository (step 3 puts a secret in it);
- from the Purplex admin ([Django admin steps](#setting-up) above): the
  Purplex address (for example `https://purplex.example.edu`), a key id and
  its secret, and one embed public id per Purplex problem.

1. **Get the repository.** Clone it (or pull) and start a branch:

   ```bash
   git clone git@github.com:<org>/<your-course>.git && cd <your-course>
   git switch -c add-purplex
   ```

2. **Copy the element.** From a Purplex checkout:

   ```bash
   mkdir -p elements
   cp -R <purplex>/integrations/prairielearn/example-course/elements/pl-purplex elements/
   ```

   That is five files: `info.json`, `pl-purplex.py`, `pl-purplex.js`,
   `pl-purplex.css`, `purplex_pl_protocol.py`. Do not edit them; take a new copy when
   Purplex changes them. If the course already has an element named
   `pl-purplex`, stop and ask.

3. **Write the course's Purplex settings** in
   `serverFilesCourse/purplex/config.json` (template:
   `example-course/serverFilesCourse/purplex/config.example.json`):

   ```json
   {"origin": "https://purplex.example.edu",
    "kid": "<key id>",
    "keys": {"<key id>": "<secret>"}}
   ```

   `origin` is scheme and host only (no path, no trailing slash). **Commit
   this file**: PrairieLearn cannot see a file that is not in the
   repository. Do **not** copy the example course's `.gitignore` (it keeps
   the file out of the Purplex repository; in your course it would keep it
   out of PrairieLearn). Never put the file under `clientFilesCourse/`,
   `clientFilesQuestion/` or a question directory: those are sent to
   browsers. Anyone who can read the repository, or browse the course files
   in PrairieLearn, can read the secret (see the
   [threat model](#threat-model)).

4. **Let questions see the student's identity.** A course **Owner** ticks
   "Allow questions to access user identity" on the course settings page in
   PrairieLearn (this is not a file). Without it every `pl-purplex` question
   shows an error box and gives no credit. For a local development copy
   only, `"options": {"questionsReceiveUserData": true}` in
   `infoCourse.json` does the same; PrairieLearn ignores it on a server.

5. **Add a question per Purplex problem**, for example
   `questions/purplex-sum/`, copied from
   `example-course/questions/purplex-debug-fix/`:
   - `info.json`: a **new** `uuid` (`uuidgen`; never reuse the example's),
     a `title`, a `topic` that exists in your `infoCourse.json`,
     `"type": "v3"`;
   - `question.html`: your instructions and
     `<pl-purplex embed="PUBLIC_ID" question="purplex-sum"></pl-purplex>`,
     with the public id from the Purplex admin and a `question` label used by
     no other question with the same embed. Auto-grade is on: decide
     whether an attempt per Purplex report suits the assessment, else add
     `auto-grade-on="full"` or `auto-grade="false"`. Other attributes:
     [The element](#the-element).

6. **Put the questions on an assessment** like any other question (for
   example `{"id": "purplex-sum", "autoPoints": 10, "maxAutoPoints": 10}`
   in a zone). Not on a **group** assessment, and never share these
   questions publicly or through a sharing set: in both cases PrairieLearn
   withholds the student's identity and the element cannot work.

7. **Commit, push and sync.** Commit `elements/pl-purplex/`,
   `serverFilesCourse/purplex/config.json` and the questions; merge as your
   course usually does; then in PrairieLearn open the course's **Sync** page
   and press "Pull from remote git repository". The sync log must show no
   errors for the new questions.

8. **Tell the Purplex admin the origin** your students see PrairieLearn on
   (for example `https://us.prairielearn.com`), if the integration does not
   list it yet. Until it does, the frame is refused by the browser.

9. **Try it as a student** with the
   [checklist](#checklist-for-a-real-prairielearn-course) below before any
   student sees the questions.

A local preview (`docker run -it --rm -p 3000:3000 -v "$PWD":/course
prairielearn/prairielearn`) shows the frame only if the Purplex integration
admits `http://localhost:3000`; a production integration normally does not,
so preview against a development Purplex or test on the real server.

## Rotating and revoking keys

- **Rotate**: add a new key and give it to the course. The course adds it to
  `keys` in `config.json` and sets `kid` to it, keeping the old key in
  `keys` (score tokens of sessions opened with the old key still verify).
  Check new launches use the new key (PrairieLearn launches list, column
  Key), then untick **Active** on the old key in Purplex; sessions opened
  with it end at their next request. A day later (score tokens expire after
  24 h) the course removes the old key from `keys`.
- **Revoke an integration**: untick its **Active**: new launches, open
  sessions and score tokens all stop.
- **Revoke one embed**: untick the embed's **Active**.

## Checklist for a real PrairieLearn course

**Still owed: a test in a real course.** Everything in this document was
checked only against the official PrairieLearn image in local development
mode with the example course (see [Testing](#testing)), never in a real
course on PrairieLearn's hosted service or an institution's server. Do this
in the owner's own course, with a test student account, before students use
it, and record the result on #227 / #228:

- [ ] The integration's origins are exactly the PrairieLearn origin students
      use (open the question; the frame must load, not show a refused-frame
      page).
- [ ] As a student (or a test student account): the frame shows the consent
      screen, not "Open this problem from its PrairieLearn page" or "could
      not confirm who you are".
- [ ] Auto-grade (default): Save and Save & Grade are hidden; solve the
      problem; PrairieLearn records the same score with no click, once.
- [ ] With `auto-grade="false"`: solve the problem; the status line under
      the frame shows the result; Save & Grade gives the same score.
- [ ] With `auto-grade="false"`: Save & Grade before solving gives "No
      Purplex result yet" and uses no attempt.
- [ ] "Try a new variant", then Save & Grade with the old token in the
      hidden input (browser console) scores 0 with the "another student, in
      another variant" message.
- [ ] As staff, open a student's open variant: the frame says "Open this
      problem from its PrairieLearn page".
- [ ] In Purplex's admin, the launch appears under PrairieLearn launches
      with the right uid, key and question label; the submission is on the
      student's PrairieLearn account.
- [ ] `config.json` is not readable from `clientFilesCourse` and not in a
      public repository.
- [ ] The research export includes the student only after they ticked the
      research box.

## Testing

- `tests/unit/test_pl_protocol.py`: shared vectors byte for byte, MACs
  recomputed with `hmac` alone, every invalid vector, tampering of every
  launch and score field, lifetimes, malformed input, stdlib-only imports.
- `tests/integration/test_embed_prairielearn.py`: launch verification
  (tampering of every field, expiry, future, replay, wrong key, unknown and
  foreign `kid`, inactive key or integration, wrong embed, flags off),
  account creation and separation, token revocation, scope denials, default
  queue and no demo caps, consent recording and gating, research export
  inclusion and exclusion, score tokens (verification with
  `pl_protocol.verify_score`, other students, ungraded, earlier, another
  embed or launch, not submitted through the embed, other problem, demo
  visitors), the last submission (per type, other students, variants,
  questions, embeds and integrations, ungraded, hidden data, the Refute
  cache and rate limit), admin key shown once,
  account deletion.
- `tests/integration/test_embed_url_denial.py` walks every URL with a
  PrairieLearn token too.
- `e2e/embed/prairielearn.spec.ts` (host profile `pl-mock`, Chromium and
  Firefox per PR): launch signed in Node (`e2e/embed/plProtocol.ts`),
  consent screen, graded submission, score token verified in Node, launch
  never in a request URL, replayed and tampered launches refused, framing
  header.

- `tests/unit/test_pl_purplex_element.py`: the element's server functions
  run directly with PrairieLearn-shaped `data`: the protocol copy is
  byte-identical and passes the shared vectors; attribute errors; the
  rendered launch verifies and names the user and seed, fresh nonce each
  render, never in the iframe `src`, secret never in the page; no user data,
  bad or missing config, closed question; missing token is a format error;
  genuine tokens set the score (also from a key being rotated out);
  another student, variant, question or embed, tampered, guessed-secret,
  launch-as-score, junk and stale tokens score 0; values in the submitted
  answers are ignored.
- `purplex/client/src/embed/__tests__/plPurplexElement.test.ts`: the
  element's script after a score arrives: saving, no answer, retry, recorded
  and not recorded results.
- `tests/integration/test_pl_purplex_element_roundtrip.py`: the element's
  `render()` launch opens a Purplex session through the API, Purplex's score
  endpoint issues a token, the element's `grade()` scores it, and refuses it
  in another variant; the launch cannot be reused.
- `e2e/prairielearn/prairielearn.spec.ts` (Playwright project
  `prairielearn`): the example course in the official PrairieLearn image
  (`e2e/prairielearn/prairielearn.sh start|stop`, local development mode),
  Purplex as for the embed tests. A new student per test, signed in with
  PrairieLearn's development login. Manual flow (`auto-grade="false"`): the
  launch the element signed names that student and the variant seed; the
  buttons show; Save & Grade before solving is a format error; consent in
  the frame, fix the code, the status line shows 100%, nothing is submitted
  until Save & Grade, which records 100%. Auto-grade: the buttons are
  hidden, solving records 100% with no click, exactly one submission;
  `full`: a 50% answer brings the buttons back and submits nothing, Save &
  Grade records 50%, a full score on a new variant is recorded with no
  click; fallbacks: a cancelled submit and a missing Save & Grade button
  bring live buttons back with "Press Save & Grade to record your score."
  and submit nothing; another answer input in the form stops auto-grade;
  the instructor preview auto-grades. After an auto-grade on the
  one-variant question: the saving message, the restored answer and result,
  "Saved to PrairieLearn", a frame that fits, no scroll on a plain visit.
  A page left while saving says that the result is not recorded.
  EiPL asks for AI consent. Negative: a
  score message posted from the page console is ignored; one posted from
  the Purplex frame's console with a token signed with a guessed secret is
  relayed, auto-graded and scores 0; a genuine token from the first variant
  scores 0 in the next variant; staff viewing a student's open variant get
  no session and nothing to auto-grade. `tests/unit/test_pl_purplex_element.py`
  also checks the two attributes (values, errors, the rendered flag).

  Local run (Purplex stack as in `.github/workflows/e2e.yml`, embed entry,
  with `seed_e2e_embeds`):

  ```bash
  e2e/prairielearn/prairielearn.sh start
  # Purplex somewhere other than :5173? PURPLEX_ORIGIN=http://localhost:<port>
  # for both commands.
  npx playwright test --project=prairielearn --reporter=list --retries=0
  e2e/prairielearn/prairielearn.sh stop
  ```

  CI: `.github/workflows/prairielearn-e2e.yml`, not a required check, on
  pull requests that touch the integration or the embed, and by hand. The
  image is about 4 GB unpacked but starts in under 20 s; the pull runs in
  the background while Purplex is set up.

## Known gaps

- Not tried on PrairieLearn's hosted service or with a real course
  repository: only the official image in development mode (see the
  [checklist](#checklist-for-a-real-prairielearn-course)).
- Shared questions and group assessments are documented to get no user
  data; not tried.
- The secret is readable by anyone with access to the course's files (see
  the threat model).
- A session lasts 2 h and cannot be renewed without a new launch: the page
  then says "Your session has ended. Reload the page to continue." (a reload
  renders a new launch).
- If no launch arrives within 20 s the page says to open the problem from
  PrairieLearn.
- The score token proves "this student earned this score in this variant";
  PrairieLearn records it when the element auto-grades (default) or the
  student presses Save & Grade. Auto-grade depends on PrairieLearn's question
  page markup and spends an attempt per report (see [Auto-grade](#auto-grade)).
