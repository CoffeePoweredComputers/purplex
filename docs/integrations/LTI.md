# LTI 1.3 embeds (Canvas)

An LMS such as Canvas opens a Purplex problem inside an assignment, and says
who the student is. The student works under an account of their own without a
Purplex login, and their best score goes to the assignment's gradebook column.
Purplex is an LTI 1.3 *tool*; Canvas is the *platform*.

The feature is off unless `LTI_EMBED_ENABLED=true` (and `DEMO_EMBED_ENABLED`,
the switch of all embeds).

One assignment is one problem. An instructor gets the problem's address on the
page of their problem set and pastes it into the assignment
([For instructors](#for-instructors)); there is no picker inside Canvas (no
deep linking).

Code: `purplex/embed/lti_views.py` (what a platform calls),
`services/lti_service.py` (login, launch, session), `services/lti_oidc.py`
(state and id_token checks), `services/lti_http.py` (every request to a
platform), `services/lti_keys.py` (the tool's own key),
`services/lti_grade_service.py` (which grade is sent, when, and what if it is
refused), `services/lti_ags.py` (how it is sent), `purplex/embed/tasks.py`,
`services/lti_embed_service.py` and `instructor_views.py` (the address an
instructor gets),
`services/identified_service.py` (sessions and consent, shared with
PrairieLearn), `purplex/client/public/lti-login.js` and
`src/embed/ltiPlatformStorage.ts` (the browser's part). No LTI library is used:
PyJWT, `cryptography` and `requests` were already dependencies.

- [How it works](#how-it-works)
- [Why the login state is kept in the platform](#why-the-login-state-is-kept-in-the-platform)
- [What is checked](#what-is-checked)
- [Grades](#grades)
- [Threat model](#threat-model)
- [Accounts, consent and research export](#accounts-consent-and-research-export)
- [Setting up](#setting-up)
- [For instructors](#for-instructors)
- [Switching off and rotating the key](#switching-off-and-rotating-the-key)
- [When a launch is refused](#when-a-launch-is-refused)
- [When a grade does not arrive](#when-a-grade-does-not-arrive)
- [Testing](#testing)
- [A local Canvas](#a-local-canvas)
- [Observed on Canvas](#observed-on-canvas)
- [Before the first real course](#before-the-first-real-course)
- [Known gaps](#known-gaps)

---

## How it works

All of this happens inside the assignment's iframe.

1. **Login.** Canvas posts to `/embed/lti/login/` that someone wants to open
   the tool. Purplex answers with a small page that keeps a signed *state* in
   the browser (in the platform's storage and, as a digest, in a cookie) and
   goes on to Canvas's authorization address.
2. **Launch.** Canvas posts that state and an *id_token*, signed by Canvas, to
   `/embed/lti/launch/`. Purplex checks both, creates or finds the account,
   records the launch and sends the browser on to
   `/embed/<public_id>/#lti=<one-time code>`.
3. **Session.** The embed page takes the code out of its address, reads the
   state back from the platform's storage, and trades both for a visitor token
   (`POST /api/embed/session/`; the cookie goes with that request). From here
   on it is an embed like any other: consent, problem, submission, result.
4. **Grade.** Once a submission is graded, Purplex sends the score from server
   to server ([Grades](#grades)). Nothing about it passes through the browser.

A reload of the course page is a new launch of the same person. Their consent
is not asked again, and their latest answer and its result are shown.

| Address | Who uses it |
|---|---|
| `/embed/lti/login/` | the platform, through the browser (GET or POST) |
| `/embed/lti/launch/` | the platform, through the browser (POST) |
| `/embed/lti/jwks/` | the platform's server: Purplex's public key |
| `/embed/lti/config.json` | the Canvas administrator, once |

## Why the login state is kept in the platform

The state proves that the browser that finishes a login is the one that
started it. The usual place for it is a cookie, but Purplex runs in a frame of
another site, where Safari and Firefox (and Chrome, for some users) block
cookies. LTI Platform Storage solves this: Canvas keeps the state in a hidden
frame of its own and hands it back to Purplex's pages by `postMessage`.

Either proof is enough. The cookie (`Secure`, `HttpOnly`, `SameSite=None`,
`Partitioned`, 10 minutes, sent to the session address only) covers platforms
without storage in browsers that allow it. With neither, the page says it could
not confirm who the visitor is; there is no anonymous fallback.

Both are checked at the last step, when the one-time code is traded, and not
when the launch arrives: whoever finished a launch in their own browser could
otherwise pass its code to somebody else's.

The browser tries for up to three seconds on each page, because the storage
frame may still be loading. Canvas keeps at most 4,096 characters per page load,
for all tools on the page together, and counts every message, so Purplex sends
few.

## What is checked

An id_token is accepted only if

- it is signed with RS256 by an RSA key of at least 2,048 bits in the
  registration's own key set (the algorithm is fixed before a key is looked
  up);
- `iss` and `aud` are the registration's issuer and client ID (and `azp` too
  when there is one or there are several audiences), and it is not expired
  (one minute of leeway);
- its `nonce` is the one in the state, and was never used before (unique in the
  database);
- it is an LTI `1.3.0` `LtiResourceLinkRequest` for an active deployment of
  the registration;
- its `target_link_uri` is an embed address of this Purplex, and that embed is
  active, in LTI mode and belongs to the same registration.

Purplex uses a platform's keys for an hour before it fetches them again, and
keeps them for a day in case the platform does not answer. A token signed with
a key it does not know makes it ask sooner, at most once a minute. One request
at a time asks; others that need the answer wait for it, three seconds at most.

## Grades

**What is sent** is the best score the student was *shown* so far, out of 100,
for work done in launches of that assignment. It never goes down. A first 0 is
sent too, so the gradebook shows that work was handed in. Purplex has no
penalties, no attempt limits and no deadlines of its own, and sends nothing
that would make one.

**When.** Grading a submission marks the grade (`LtiGrade`, one row per person
and gradebook column) in the same database transaction, and a Celery task
(`embed.send_lti_grades`) sends it a moment later, but only when the score is
better than what the course site has. The beat task `embed.send_due_lti_grades`
looks every minute for grades that are due: refused earlier, or left behind by
a worker that stopped. So **both a Celery worker and beat must run**, with the
same `LTI_*` settings as the web process.

**A slow platform holds nobody up.** The worker that sends grades also grades
the submissions of all students. So each registration has one sender at a time,
which sends its due grades one after another, and one that does not answer (or
throttles, or gives no access token) is left alone for a minute. However many
grades wait for it, it holds one worker slot. The cost: after a whole lecture
submits at once, the last grades arrive a little later.

**Which column.** A column is known by its address without the host, so it
stays the same column, and keeps its best score, when a school changes the
domain of its Canvas or the tool is installed anew.

**What is not sent**: work of anyone who is not a learner of the course
(instructors, assistants, designers), and work in launches without a gradebook
column or without permission to post scores. The page says so.

**When the platform refuses it.** After a timeout, a 408, 429 or 5xx, a
throttled 403 (Canvas's usual answer to too many requests), a 401 that a new
access token does not cure, Canvas's 422 for an assignment that is not
published, or when no access token is given, Purplex tries again after 1, 5,
15, 60, 180 and 360 minutes and then every 12 hours, for about a week (longer
when many grades wait for a platform that is down: it is asked for one of them
a minute). Any other refusal is final: the row keeps the reason. The student's
next graded submission sends the grade again in either case, and so does
*Resend* in the admin, at once.

**In Canvas.**

- The first score creates the submission, dated when the student did the work,
  not when it was sent. It is the one Canvas attempt Purplex uses: a better
  score later only changes the grade (`new_submission: false`), so it cannot
  run into an *Allowed Attempts* limit.
- Because of that, **an assignment's late policy goes by the first graded
  submission.** Better work after the due date still raises the grade, and
  Canvas does not mark it late. To stop that, use the assignment's *Until* date:
  Canvas then no longer opens the tool (a page that is open already goes on
  working).
- **A grade typed in by hand is replaced** when Purplex next sends a better
  score of its own. Purplex does not read the gradebook, so it cannot tell. It
  compares only with what it sent before.
- Points: Canvas scales the score to the assignment's points.

The access token (OAuth 2.0 client credentials; Purplex signs the request for it
with its own key) is kept in the cache until a minute before it expires.

## Threat model

| Threat | Mitigation |
|---|---|
| Someone forges a launch to act as another student | The id_token is signed by the platform; see the checks above (each one tested). |
| A launch is replayed (from a log, the history, a proxy) | The nonce and the one-time code each work once; the code for two minutes. |
| An attacker makes a victim's browser open the attacker's launch, so that the victim works under the attacker's account | The session needs the state from this browser's own platform storage, or this browser's cookie. A launch that was started or finished in another browser gets none (E2E: "a login of another browser opens nothing", "a launch finished in another browser"). |
| The browser is sent to an address an attacker chose | The authorization address and the launch address come from the registration and `LTI_TOOL_BASE_URL`, never from the request or its `Host` header. |
| Another site frames the problem or the login pages | `frame-ancestors` names the registration's course page origins; nobody may frame a page whose platform is not known. |
| Another page reads or plants the state | Messages go to, and are taken from, the platform's own origin only. |
| A platform that hangs keeps Purplex from grading other students | One sender per registration, limits on the time of a request and of the task, and a minute's pause after a failure ([Grades](#grades)). |
| Purplex is made to send requests to an address of an attacker's choice (SSRF) | `lti_http` sends only to the registration's own origins, follows no redirect, limits time and size, and needs https (`LTI_ALLOW_HTTP_PLATFORMS` is for development; production refuses to start with it). An architecture test fails when another module sends requests. |
| A student sends themselves a grade | Nothing in the browser can: the score comes from Purplex's own submissions, and the page can only ask how far it is. |
| A launch names an address of an attacker's as gradebook column | It would have to be signed by the platform, and `lti_http` sends to the registration's own origins only. |
| Secrets in logs | Tokens, states, nonces, codes and what a platform says when it refuses a grade are never logged (the last is on the grade's admin page). The Sentry event of a launch or session request is sent without the request's body, its query and the local variables of the stack, which also hold the name and email; an event from the LTI services in a worker without the local variables. The code travels after the `#`, which browsers do not send. |
| Someone with access to the server's settings | They can sign as Purplex, not as a student: identities are signed by the platform. Rotate the key (below). |

## Accounts, consent and research export

- One Purplex account per person **per registration** (`LtiAccount`, unique on
  registration and `sub`, the platform's opaque ID), created on the first
  verified launch: `account_kind="lti"`, no password, no Firebase account,
  placeholder email `<uuid>@lti.invalid`. It is **never merged** with any other
  account, whatever name or email the platform sends.
- The consent screen says that the best score is sent to the course site. To a
  teacher, and on a page without a gradebook column, it says that none is.
- The name and email are kept on the `LtiAccount` when the platform sends them
  (that is up to its administrator: the *privacy level* in Canvas), and
  updated at each launch.
- Consent works as in PrairieLearn embeds: AI processing where the problem
  needs it, and optional research use, each an append-only `UserConsent`
  record. See
  [PRAIRIELEARN.md](PRAIRIELEARN.md#accounts-consent-and-research-export).
- Research exports include an LTI account exactly when its latest
  `RESEARCH_USE` record is a grant, without the platform's name, email or ID.
  A person's own data export contains them, and the grades that were sent.
- Work in Canvas belongs to no Purplex course. One export still finds it by
  course: the administrators' progress history
  (`/api/admin/research/progress-history/?course=`) takes everything done in
  the course's problem sets. If the set behind a Canvas link is also linked to
  a Purplex course, that export has the Canvas students who agreed to research
  use too, with their `lti_...` usernames. To keep them apart, use a set
  linked to no course for Canvas.
- The demo purge does not touch these accounts. Deleting the user removes the
  `LtiAccount`, its launches and its grades here; a grade that was sent stays
  in the course site.
- As for PrairieLearn students, there are no demo caps and no demo queue; the
  normal limits apply.

## Setting up

### 1. Purplex: the key and the settings

```bash
python manage.py lti_generate_key /path/to/new-file
```

writes one line `LTI_TOOL_PRIVATE_KEY='...'` into a new file only you can read,
and prints the key's ID, never the key. Move the line into the environment
file, delete the file, and set:

```
DEMO_EMBED_ENABLED=true
LTI_EMBED_ENABLED=true
LTI_TOOL_BASE_URL=https://purplex.org
```

`LTI_TOOL_BASE_URL` is Purplex's public address. Production does not start with
LTI on and one of the other two missing. Afterwards
`https://purplex.org/embed/lti/config.json` and `.../embed/lti/jwks/` answer.

### 2. Canvas: the developer key and the app

By an administrator of the whole account (the *root account*). The names are
those of `release/2026-05-20.143`; Canvas is moving this from *Developer Keys*
to *Apps*. On a local Canvas we clicked through pasting the JSON, making the app
available everywhere, and the instructor's steps below. The exception for one
course and the privacy level were set through Canvas's API, and **Enter URL**
needs https, so it was not tried.

What the administrator needs from us is one address,
`https://purplex.org/embed/lti/config.json`. It holds the rest:

| In Canvas | Value |
|---|---|
| Redirect URI, Target Link URI | `https://purplex.org/embed/lti/launch/` |
| OpenID Connect Initiation URL | `https://purplex.org/embed/lti/login/` |
| Public JWK URL | `https://purplex.org/embed/lti/jwks/` |
| Domain | `purplex.org` |
| Permission (scope) | *Can create and update submission results for assignments associated with the tool*, nothing else |
| Privacy level | anonymous |
| Placements | none |

The JSON at that address:

```json
{
  "title": "Purplex",
  "description": "Programming problems with automatic feedback",
  "oidc_initiation_url": "https://purplex.org/embed/lti/login/",
  "target_link_uri": "https://purplex.org/embed/lti/launch/",
  "public_jwk_url": "https://purplex.org/embed/lti/jwks/",
  "scopes": [
    "https://purl.imsglobal.org/spec/lti-ags/scope/score"
  ],
  "extensions": [
    {
      "platform": "canvas.instructure.com",
      "tool_id": "purplex",
      "domain": "purplex.org",
      "privacy_level": "anonymous",
      "settings": {
        "placements": []
      }
    }
  ],
  "custom_fields": {}
}
```

1. **Admin → Developer Keys → + Developer Key → + LTI Key.** Method **Paste
   JSON** with the contents of that address, or **Enter URL** with the address
   itself. Canvas fills in the redirect URI. Give the key a name and save. It is
   on at once, and its number under *Details* is the **client ID**.
2. **Admin → Apps → Manage → Purplex.** Canvas has installed the app for the
   whole account, but as **Not Available**: until that changes, students who
   open the assignment land on the course's home page. The pencil next to it
   makes it *Available* everywhere. To try it in one course first, leave it and
   use **Add Exception** for that course.
3. Note the **Deployment ID** on the same page. It stays the same when the app
   goes from one course to all of them.
4. Leave the app *locked*, as it is. Unlocked, it can also be installed in a
   single course by client ID, and each such installation has a deployment ID of
   its own that Purplex refuses until it is registered (step 3).
5. Only if Purplex should have the students' names and emails: **Configuration
   → Edit → Data Sharing**, privacy level *public*. Otherwise it gets an opaque
   ID.

A Canvas without the *Apps* page should have the older way (not tried here):
**Settings → Apps → + App → By Client ID**, once for the account, with the
deployment ID in the app's gear menu. Installing a *locked* app by client ID is
refused (*This app has been locked by an administrator*), for administrators
too.

### 3. Purplex: the registration

Django admin, **LTI registrations → Add**. For a Canvas hosted by Instructure:

| Field | Value |
|---|---|
| Issuer | `https://canvas.instructure.com` (for every hosted Canvas, whatever its own address) |
| Client ID | from step 2 |
| Authorization URL | `https://sso.canvaslms.com/api/lti/authorize_redirect` |
| Token URL | `https://sso.canvaslms.com/login/oauth2/token` |
| Key set URL | `https://sso.canvaslms.com/api/lti/security/jwks` |
| Allowed origins | every address students open that Canvas at, one per line (`https://canvas.example.edu`) |
| Deployments | the deployment ID from step 2; one line per installation, usually a single one |

A self-hosted Canvas uses its own issuer and host for all of them.

If the app is removed and installed again, Canvas gives it a new deployment ID:
add that one too. The students' work stays theirs, because the assignment keeps
its ID and its gradebook column.

### 4. Check it

```bash
python manage.py lti_check <client ID>
```

checks the settings, the registration, the platform's key set and that the
platform gives Purplex an access token for posting scores. It sends no grade.
If the token is refused, compare the token URL and the client ID, and see that
the developer key is on and has the scope *Can create and update submission
results for assignments associated with the tool*.

From here on instructors need no administrator.

## For instructors

1. In Purplex: **My Problem Sets → Edit** on a set of yours that has the
   problem, then **Canvas link** next to the problem, and **Copy**. With more
   than one course site connected, choose yours first. A problem you have just
   added gets its link once the set is saved.
2. In Canvas: **Assignments → + Assignment**.
3. **Submission Type: External Tool**, and paste the address
   (`https://purplex.org/embed/…/`) as the External Tool URL. Leave **Load This
   Tool In A New Tab** unticked.
4. **Save & Publish.** *View as Student* shows what a student sees; answers
   given there are graded and go to Canvas's *Test Student*.

The address of a problem in a set stays the same, however often you ask for it,
and can be used in several assignments. Keep the problem in the set: taken out,
it no longer opens in Canvas. The set also decides whether students see the
correct answer of a multiple-choice problem after they submit.

Students' best scores then appear in the gradebook by themselves. When you open
the problem as the instructor it says *Preview: no score is sent to your course
site.*

The address takes the options of every embed (`?lang=es`, `?theme=dark`; see
[EMBED.md](EMBED.md)). The frame's height is set by Purplex.

### What the Canvas link does

The first time, it creates an LTI embed for the problem, the problem set (the
submissions are recorded under it) and the registration; after that it finds
it. Only the set's owner gets it, and only while LTI is on and there is an
active registration: otherwise the page has no such button. An embed that an
administrator made inactive stays so, and the instructor is told. An inactive
problem gets no address either, because it would not open for students.

**The administrator's alternative**, for a set of somebody else's say: Django
admin, **Embeds → Add**, with mode `LTI 1.3`, the registration, the problem and
a problem set containing it. After saving, **Address for the course site** shows
what to give to the instructor.

## Switching off and rotating the key

- **One problem:** untick *Active* on the embed. **One Canvas:** untick it on
  the registration; **one installation:** on the deployment. **Everything:**
  `LTI_EMBED_ENABLED=false`. Each also ends the sessions that are open.
- **A new tool key:** run `lti_generate_key` again, replace the line in the
  environment file and restart the web and Celery processes. The key's ID
  changes with it, and platforms fetch the new key from `/embed/lti/jwks/`.
  Nothing has to change in Canvas. Only grades use this key; one that the
  platform refuses before it has fetched the new key is sent again.

## When a launch is refused

When Canvas shows the course's **home page** instead of the problem, Purplex was
never asked: the app is off, or not available to that course (step 2 of
[Setting up](#setting-up)).

Otherwise the visitor sees one sentence; the log has the reason
(`LTI launch refused: registration=<id> reason=<code>`):

| Reason | Meaning |
|---|---|
| `LTI login refused: no active registration ...` | issuer or client ID differ from the registration's; the line shows what was sent |
| `deployment` | the deployment ID is not listed at the registration, or not active; a new installation has a new one |
| `embed` | no active LTI embed of this registration at that address |
| `target` | the assignment's address is not an embed address, or `LTI_TOOL_BASE_URL` is not the address in the assignment |
| `iss`, `aud`, `azp` | the token is for another platform or tool |
| `keys_unavailable`, `kid`, `signature` | the key set URL is wrong or not reachable, or the platform changed its key within the last minute |
| `expired`, `not_yet_valid` | a clock is wrong |
| `state`, `state_expired` | not a login of this Purplex, or more than ten minutes ago |
| `browser` | neither the storage nor the cookie proved that this browser started the login; for a visitor who did get in, `LTI session started` says which one did (`proof=`) |
| `code`, `replay` | the page was opened a second time (Back, a copied address) or after two minutes; reloading the course page helps |
| `nonce` | the token belongs to another login |
| `platform_error` | Canvas refused the login itself; the line before says why |

A frame that stays empty, or a browser's own "refused to connect" page, means
that the course page's origin is missing in **Allowed origins**.

## When a grade does not arrive

The student sees one sentence above the results. Staff find the rest in the
Django admin under **LTI grades**: the status, the last reason and when it is
tried again. *Resend* sends the chosen grades at once.

| Reason | Meaning |
|---|---|
| no row at all | the person is not a learner, or the assignment has no gradebook column (an External Tool link in a module or page has none), or nothing was graded yet |
| "To be sent" for more than a minute or two | the platform is in trouble, and another of its grades has the reason; or no Celery worker or no beat is running, the registration is inactive, or LTI is switched off |
| `No access token: 400 ...` | the developer key is off or lacks the scope, or the platform cannot fetch `/embed/lti/jwks/`; run `lti_check` |
| `401 Invalid Developer Key` | the developer key was switched off after a token was given |
| `404` | the assignment was deleted |
| `422 This assignment is still unpublished` | it is sent within the retry times above once the assignment is published; *Resend* does it at once |
| another `422` | Canvas says why: the course has ended, or the person is not a student (any more) |
| not on an origin of the registration | the gradebook column is on an address missing in **Allowed origins** |
| `LTI_TOOL_PRIVATE_KEY is not set` | the Celery worker runs without the setting |

## Testing

- `tests/unit/test_lti_oidc.py`, `test_lti_keys_and_http.py`: every check of
  the state and the id_token, the key cache, the requests to a platform.
- `tests/unit/test_lti_ags.py`: the signed request for a token, the score, the
  token cache, how refusals are read.
- `tests/unit/test_lti_architecture.py`: only `lti_http` sends requests.
- `tests/integration/test_embed_lti.py`: login, launch, session, accounts,
  consent, submissions, framing, logs and flags, against `FakePlatform`
  (`tests/lti_platform.py`, fixture `lti_platform`).
- `tests/integration/test_embed_lti_grades.py`: from a launch to the gradebook
  for every activity type, which score is sent, refusals and retries, the
  sweeper, one sender per platform, the admin and `lti_check`.
- `tests/integration/test_instructor_lti_embed_api.py`: who gets the address of
  a problem, and when; `src/components/content/__tests__/canvasLink.test.ts`:
  the *Canvas link* on the page.
- `tests/integration/test_embed_url_denial.py` walks every URL with an LTI
  visitor's token too.
- `src/embed/__tests__/ltiPlatformStorage.test.ts`: the login page's script and
  the embed page's reading of the state.
- `e2e/embed/lti.spec.ts`: whole launches in Chromium and in Firefox with
  third-party cookies blocked, against a mock Canvas on two origins
  (`e2e/embed/ltiPlatform.ts`). Locally, with the stack of
  `.github/workflows/e2e.yml` (embed entry) and after `seed_e2e_embeds`:

  ```bash
  node e2e/embed/ltiPlatform.ts &          # Node 22.18 or later
  npx playwright test --project=embed --project=embed-firefox e2e/embed/lti.spec.ts
  ```

  `http://127.0.0.1:9002/course?embed=e2e-lti-mcq&user=ada` is its course page.
  Restarting it makes a new key, which Purplex accepts a minute after it last
  fetched one. `http://127.0.0.1:9002/test/scores?user=ada` lists the scores it
  was sent. Purplex needs an `LTI_TOOL_PRIVATE_KEY` for that (`lti_generate_key`).
- `e2e/embed-worker/lti-grade.spec.ts`: one grade sent by a real Celery worker.
- `e2e/canvas/canvas.spec.ts`: a real Canvas, by hand only (next section).

## A local Canvas

`e2e/canvas/canvas.sh` runs the open-source Canvas LMS in Docker, at one pinned
release, on `http://127.0.0.1:8900`. It is not in CI: the first build takes
about 15 minutes and 12 GB. The clone, the generated passwords and the API token
are under `~/.cache/purplex-canvas/`, outside this repository, so that every
checkout uses the same Canvas.

```bash
e2e/canvas/canvas.sh build && e2e/canvas/canvas.sh start    # once
e2e/canvas/canvas.sh token
```

Purplex must run on `http://localhost:5173` (another site than `127.0.0.1`, so
the browser's rules for third parties apply), with a **real worker and beat**:

```bash
python manage.py lti_generate_key /path/to/key-file       # once
set -a; . /path/to/key-file; set +a
export DEMO_EMBED_ENABLED=true LTI_EMBED_ENABLED=true LTI_ALLOW_HTTP_PLATFORMS=true
export LTI_TOOL_BASE_URL=http://localhost:5173
export USE_MOCK_FIREBASE=true USE_MOCK_OPENAI=true CELERY_EAGER=false
python manage.py migrate && python manage.py create_test_users && python manage.py seed_e2e_data
python manage.py runserver &
celery -A purplex.celery_simple worker -l info --pool=gevent --concurrency=4 &
celery -A purplex.celery_simple beat -l info &
(cd purplex/client && npx vite --host localhost) &

e2e/canvas/canvas.sh provision     # registers Purplex, makes a course
python manage.py seed_e2e_lti ~/.cache/purplex-canvas/state/provision.json
python manage.py lti_check <the client ID that provision printed>

npx playwright test --project=canvas            # Chromium, about 8 minutes
npx playwright test --project=canvas-firefox    # third-party cookies blocked
npx playwright test --project=canvas-webkit
```

`provision` can be run again at any time; do so after making a new tool key.
Its state file has the logins of a teacher and two students, for trying things
by hand. `canvas.sh stop` keeps everything, `canvas.sh reset` deletes the users
and courses.

This Canvas is given Purplex's key itself, not its address (`public_jwk`
instead of `public_jwk_url`): from inside its container it cannot reach
Purplex, and it refuses a key address on plain http.

## Observed on Canvas

On `release/2026-05-20.143` in Docker, 2026-12-28, in Chromium and in Firefox
with third-party cookies blocked. WebKit was not run. "By its source" means read
in Canvas's code, not seen. "Mock" is `e2e/embed/ltiPlatform.ts`, which stands
in for Canvas in CI.

| What | Canvas | Mock |
|---|---|---|
| `iss` | `https://canvas.instructure.com`, also when self-hosted (unless configured) | its own |
| Login request | form post into the frame, with `lti_storage_target=post_message_forwarding` and an `lti_message_hint` of about 480 characters that is good for 5 minutes (by its source) | same, short hint |
| Authorization | the first request arrives without Canvas's own cookie; Canvas repeats it by itself | answers at once |
| Login hints used twice | posts `error=launch_no_longer_valid` and no id_token | not imitated (integration test) |
| Key set | three 2,048-bit keys, may be cached for 10 days | one key |
| Platform Storage | one store for all tools of that Canvas; 4,096 characters per page load, every value sent counts (our state takes 289) | same |
| Frame that keeps it | on Canvas's own origin here, on `sso.canvaslms.com` when hosted by Instructure (by its source) | another origin |
| Privacy level anonymous / public | no name or email / both; `sub` is the same | as the test asks |
| Roles | teachers get a gradebook column and the permission to post scores too, so a preview is decided by role | same |
| *View as Student* | a learner with the extra role `TestUser`; scores are taken | not imitated |
| *Load This Tool In A New Tab* | works, by the cookie (`proof=cookie`) | not imitated |
| App off or not available | the student is sent to the course's home page, Purplex is not called | not imitated |
| Access token | valid for an hour; still given while the app is off | valid for an hour |
| Score with the app off | `401 Invalid Developer Key`, taken again once it is on | as the test asks |
| Score for an unpublished assignment | 422, taken after publishing | as the test asks |
| Score lower than the one before | **taken**: only Purplex keeps the best | taken |
| Score with an earlier timestamp | 400; an equal one is taken | both 400 |
| First score / better score | one attempt, dated by `submittedAt` / no further attempt, also where one is allowed | same |
| Same first score twice (the answer was lost) | still one attempt | same |
| Canvas frozen (`docker pause`) | no answer in 10 s; it still books the score when it goes on, and the one Purplex sends again changes nothing | not imitated (integration test) |
| `lti.frameResize` with a height only | followed | followed |

## Before the first real course

What neither the mock nor a local Canvas can show. Do it with the university's
Canvas in a course without students:

- [ ] The developer key with **Enter URL**: Canvas reads `config.json` and
  Purplex's key set over https.
- [ ] `lti_check` is all `ok`. It is the first use of the hosted sign-in host
  and of our key set's address.
- [ ] A student's launch in Chrome, Firefox and **Safari on a Mac and an
  iPhone**, with Safari's *Prevent cross-site tracking* on. The log says
  `proof=storage`. Playwright's WebKit is not Safari.
- [ ] The same in Canvas's own student app, or tell instructors that it needs a
  browser.
- [ ] A wrong, a right and a wrong answer: the gradebook has full points and one
  attempt. If the grade is refused as "not on an origin of the registration",
  the gradebook column is on another address of that Canvas: add it to
  **Allowed origins**.
- [ ] Every address students use for that Canvas opens the problem (a custom
  domain and the `*.instructure.com` one).
- [ ] The teacher gets the preview, *View as Student* a grade for *Test
  Student*.
- [ ] An assignment with a due date and a late policy: better work after the due
  date does what the instructor expects ([Grades](#grades)).
- [ ] The app is switched off and on again: grades of that time arrive within
  minutes.
- [ ] The names and emails in **LTI accounts** are as agreed with the
  university: none at privacy level anonymous.
- [ ] nginx's limit is high enough for a class that starts at once ([Known
  gaps](#known-gaps)).

## Known gaps

- **Changing which problem an assignment opens** keeps the grade it has: the
  best score of the assignment's column stays, whatever problem it was for. Make
  a new assignment instead.
- **A whole class behind one address.** nginx allows 10 requests a second per
  client address, with a burst of 20 (zone `general`,
  `nginx/sites-available/app.conf`), and a first launch takes four of them:
  login page, its script, launch, embed page. When more than about five
  students behind one campus address open an assignment in the same second,
  some see an error; a reload helps. Raise the limit before using it in a
  lecture.
- **A new tab** has no platform storage and relies on the cookie, which
  browsers allow there. **No storage and no third-party cookies** at the same
  time cannot work.
- **Texts** other than English were not checked by a native speaker.
- Not planned here: deep linking, course rosters, Dynamic Registration, and
  LTI 1.1.
