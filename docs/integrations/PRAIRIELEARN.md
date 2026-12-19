# PrairieLearn embeds

A PrairieLearn question can show one Purplex problem in an iframe and give
credit for it. Unlike the anonymous demo ([EMBED.md](EMBED.md)), the student
is **identified** (their PrairieLearn `uid`), their work is kept under their
own Purplex account, and the score reaches PrairieLearn as a **signed score
token** that the question's server-side `grade()` verifies.

Status: the Purplex side is built (this document). The PrairieLearn element
(`pl-purplex`) that renders the iframe, signs launches and verifies score
tokens is the next step (#228); until then `e2e/embed/host/pl-mock.html`
stands in for it. Off unless both `DEMO_EMBED_ENABLED` and
`PRAIRIELEARN_EMBED_ENABLED` are `true`.

- [What PrairieLearn gives question code](#what-prairielearn-gives-question-code)
- [How it works](#how-it-works)
- [Protocol](#protocol)
- [What the element must do](#what-the-element-must-do)
- [Threat model](#threat-model)
- [Accounts, consent and research export](#accounts-consent-and-research-export)
- [Queue and limits](#queue-and-limits)
- [Setting up](#setting-up)
- [Rotating and revoking keys](#rotating-and-revoking-keys)
- [Testing](#testing)
- [Known gaps](#known-gaps)

---

## What PrairieLearn gives question code

From the PrairieLearn documentation
([question `server.py`](https://docs.prairielearn.com/question/server/),
read 2026-12-19; **not yet checked in a running PrairieLearn**, which is
what #227 asks for):

- **Student:** `data["options"]["user"]["uid"]` (always present when user
  data is given; `uin` and `name` may be `None`). It is given only when the
  course has opted in ("questions receive user data": a course owner sets it
  on the course settings page; locally `"questionsReceiveUserData": true`
  under `"options"` in `infoCourse.json`, development mode only) **and** the
  question is not shared publicly or imported through a sharing set. It is
  the student who owns the variant, also when staff view it. Group
  assessments get `None` (no single owner): they cannot use this element.
- **Variant:** `data["variant_seed"]`. PrairieLearn does not give question
  code a variant id, question id, course instance id or assessment id; the
  launch's `question`, `course_instance` and `assessment` fields hold
  whatever the question author configures in the element (they may be
  empty).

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
                                                 PL page puts S in a hidden input; student presses Save & Grade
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
problem, made **after the launch** was recorded (work from an earlier page
view does not earn a token for this variant); signed with the launch's key.

## What the element must do

(For whoever builds `pl-purplex`; the Purplex side assumes exactly this.)

1. Keep the shared secret where students cannot read it (for example in
   `serverFilesCourse/`), never in `clientFiles*`, question HTML or
   `data["params"]`, which reach the browser.
2. In `render()`, every time: `pl_protocol.sign_launch(secret, kid,
   embed=..., uid=data["options"]["user"]["uid"],
   variant=str(data["variant_seed"]), question=..., ...)` with a fresh nonce
   (the default). If `data["options"]["user"]` is `None`, render an error
   instead (user data not enabled, shared question, or group assessment).
3. Put the launch into the page as data (for example a `data-` attribute or
   a JSON script element), **not** into the iframe's `src`. The iframe `src`
   is `https://<purplex>/embed/<public_id>/` only.
4. Client script: when the iframe sends `SPLICE.getState` (`event.source` is
   the iframe's window, `event.origin` is the Purplex origin), reply with
   `SPLICE.getState.response` and post
   `{subject: "purplex.launch", launch}` to the iframe with target origin
   = the Purplex origin. On `SPLICE.reportScoreAndState` from the same
   source and origin, write `score_token` into the element's hidden input.
5. In `grade()`: `pl_protocol.verify_score(token, {kid: secret},
   embed=<configured public_id>, uid=data["options"]["user"]["uid"],
   variant=str(data["variant_seed"]), question=<configured>)`, using values
   PrairieLearn itself provides, never ones from the submitted answers; set
   `data["partial_scores"]` / score to `claims["score"] / 100`. Any
   `TokenError`: score 0 with feedback "No verified Purplex score".

## Threat model

| Threat | Mitigation |
|---|---|
| Browser or host page forges a score | Score tokens are HMACs under a key only Purplex and the PrairieLearn server hold; the browser only relays them. |
| Student replays a token earned by another student, in another variant or question | `grade()` checks `uid`, `variant`, `embed`, `question` against PrairieLearn's own values (`mismatch`). |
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

## Accounts, consent and research export

- One Purplex user per PrairieLearn `uid` **per integration**
  (`PrairieLearnAccount`, unique on integration + uid), created on the first
  verified launch: `account_kind="pl"`, no password, no Firebase account,
  placeholder email `<uuid>@pl.invalid`, `firebase_uid="pl:<uuid>"`. Never
  merged with any Firebase account, even one with the same email. The same
  `uid` in two integrations is two accounts.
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
  (`purplex/embed/scope.py`; the score endpoint `embed_score` refuses any
  non-PrairieLearn token) and its 16 KB request body limit.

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

## Rotating and revoking keys

- **Rotate**: add a new key, give it to the course, check new launches use
  it (PrairieLearn launches list, column Key), then untick **Active** on the
  old key. Sessions opened with the old key end at their next request.
- **Revoke an integration**: untick its **Active**: new launches, open
  sessions and score tokens all stop.
- **Revoke one embed**: untick the embed's **Active**.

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
  `pl_protocol.verify_score`, other students, ungraded, earlier, other
  problem, demo visitors), admin key shown once, account deletion.
- `tests/integration/test_embed_url_denial.py` walks every URL with a
  PrairieLearn token too.
- `e2e/embed/prairielearn.spec.ts` (host profile `pl-mock`, Chromium and
  Firefox per PR): launch signed in Node (`e2e/embed/plProtocol.ts`),
  consent screen, graded submission, score token verified in Node, launch
  never in a request URL, replayed and tampered launches refused, framing
  header.

Not yet tested: a real PrairieLearn (container fixture, #228), real
`questionsReceiveUserData` behaviour (#227).

## Known gaps

- The PrairieLearn element does not exist yet; the user-data behaviour is
  from the documentation, not observed.
- A session lasts 2 h and cannot be renewed without a new launch: the page
  then says "Your session has ended. Reload the page to continue." (a reload
  renders a new launch).
- If no launch arrives within 20 s the page says to open the problem from
  PrairieLearn.
- The score token proves "this student earned this score in this variant";
  PrairieLearn records it only when the student presses Save & Grade after
  the result appears.
