# LTI 1.3 embeds (Canvas)

An LMS such as Canvas opens a Purplex problem inside an assignment, and says
who the student is. The student works under an account of their own without a
Purplex login, and their best score goes to the assignment's gradebook column.
Purplex is an LTI 1.3 *tool*; Canvas is the *platform*.

The feature is off unless `LTI_EMBED_ENABLED=true` (and `DEMO_EMBED_ENABLED`,
the switch of all embeds).

One assignment is one problem. An instructor pastes the embed's address into
the assignment; there is no picker inside Canvas (no deep linking).

Code: `purplex/embed/lti_views.py` (what a platform calls),
`services/lti_service.py` (login, launch, session), `services/lti_oidc.py`
(state and id_token checks), `services/lti_http.py` (every request to a
platform), `services/lti_keys.py` (the tool's own key),
`services/lti_grade_service.py` (which grade is sent, when, and what if it is
refused), `services/lti_ags.py` (how it is sent), `purplex/embed/tasks.py`,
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
frame may still be loading. Canvas keeps at most 4,096 characters and 500
entries for a tool per page load and counts every message, so Purplex sends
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
- The consent screen says that the best score is sent to the course site.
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

### 2. Canvas: the developer key

By a Canvas administrator, under **Admin → Developer Keys → Add → LTI Key**:

1. Method **Paste JSON** (or **Enter URL**) with the contents (or the address)
   of `https://purplex.org/embed/lti/config.json`.
2. **Redirect URIs** must be `https://purplex.org/embed/lti/launch/`. Canvas
   takes it from the JSON's `target_link_uri` when nothing is entered; check it.
3. Privacy level: the JSON asks for `anonymous`, so that only the opaque ID is
   sent. To have the students' names and emails in Purplex too, set it to
   `public`.
4. Save, switch the key **on**, and note its number: the **client ID**.
5. Install the app by client ID, once, for the whole account or a sub-account
   (**Settings → Apps → + App → By Client ID**), and note its **deployment ID**
   (*Deployment Id* in the app's gear menu). Every installation has an ID of its
   own that Purplex refuses until it is registered (step 3), so installing it
   course by course means a line in Purplex for each course.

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
| Deployments | the deployment ID from step 2; one line per installation |

A self-hosted Canvas uses its own issuer and host for all of them.

If the app is removed and installed again, Canvas gives it a new deployment ID:
add that one too. The students' work stays theirs, because the assignment keeps
its ID and its gradebook column.

### 4. Purplex: an embed per problem

**Embeds → Add**: mode `LTI 1.3`, the registration, the problem, and a problem
set containing it (submissions are recorded under it; use one linked to no
course). After saving, **Address for the course site** shows what to give to
the instructor.

### 5. Check it

```bash
python manage.py lti_check <client ID>
```

checks the settings, the registration, the platform's key set and that the
platform gives Purplex an access token for posting scores. It sends no grade.
If the token is refused, compare the token URL and the client ID, and see that
the developer key is on and has the scope *Can create and update submission
results for assignments associated with the tool*.

## For instructors

1. In Canvas: **Assignments → + Assignment**.
2. **Submission Type: External Tool**, and paste the address you were given
   (`https://purplex.org/embed/…/`) as the External Tool URL. Leave **Load This
   Tool In A New Tab** unticked.
3. Save and publish. "Student View" shows what a student sees.

Students' best scores then appear in the gradebook by themselves. When you open
the problem as the instructor it says *Preview: no score is sent to your course
site.*

The address takes the options of every embed (`?lang=es`, `?theme=dark`; see
[EMBED.md](EMBED.md)). The frame's height is set by Purplex.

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

The visitor sees one sentence; the log has the reason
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

Playwright's WebKit is not Safari: try Safari by hand before students use this.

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
