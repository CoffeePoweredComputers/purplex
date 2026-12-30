# Embedded demo: runbook

Purplex problems can be framed by outside web pages. Phase 1 (this document)
is the **anonymous demo**: any HTTPS site may frame one problem, every visitor
gets a throwaway account, and their work runs on a separate Celery worker and
Docker daemon. The feature is off unless `DEMO_EMBED_ENABLED=true`.
SPLICE embeds (practice level, for SPLICE consumers such as interactive
textbooks) are the same with a few differences, described in
[SPLICE.md](SPLICE.md). PrairieLearn embeds are different: identified
students, a signed launch, credit through a signed score token, behind
`PRAIRIELEARN_EMBED_ENABLED` as well; see
[PRAIRIELEARN.md](PRAIRIELEARN.md). LTI 1.3 embeds, for an LMS such as Canvas,
have identified students too, behind `LTI_EMBED_ENABLED`; see
[LTI.md](LTI.md).

Code: `purplex/embed/` (model, session/consent/problem endpoints, token, scope
gate, demo caps), `purplex/client/embed.html` + `src/embed/` (the page),
`purplex/client/public/embed.js` (optional host helper),
`purplex/problems_app/services/demo_queue_service.py` (queue guard).
Settings reference: [`docs/deployment/CONFIGURATION.md`](../deployment/CONFIGURATION.md),
sections "Demo queue (embedded demo)", "Client IP" and "Framing".

- [How it works](#how-it-works)
- [Creating an embed](#creating-an-embed)
- [Host snippet](#host-snippet)
- [Settings](#settings)
- [Switching on in production](#switching-on-in-production)
- [Switching off](#switching-off)
- [What to watch](#what-to-watch)
- [Burst test](#burst-test)
- [Known gaps](#known-gaps)
- [Data handling](#data-handling)
- [Manual browser checklist](#manual-browser-checklist)

---

## How it works

1. The host page frames `https://purplex.org/embed/<public_id>/`. Django
   serves the Vite embed entry (`dist/embed.html`) with
   `Content-Security-Policy: frame-ancestors https:` (`https: http:` for a
   SPLICE embed) and no `X-Frame-Options`;
   every other route still forbids framing. nginx serves it from its own
   `location /embed/`.
2. The page shows a notice ("sent to an AI service, not used for research,
   deleted after 30 days"). **Start** calls `POST /api/embed/session/`, which
   creates a demo user (`UserProfile.account_kind="demo"`,
   `firebase_uid="demo:<uuid>"`) and returns a signed token (HS256, 2 h), then
   `POST /api/embed/consent/`, which records `AI_PROCESSING` consent only.
3. Every API call carries `Authorization: Embed <token>`. No cookies, no
   Firebase, no CSRF. The token lives in memory and `sessionStorage` (a reload
   in the same tab keeps the visitor; if storage is blocked it lives in memory
   only). On a 401 the page starts a new session once and retries.
4. `EmbedScopeMiddleware` (`purplex/embed/middleware.py`) denies by default:
   an embed token reaches only the views in `purplex/embed/scope.py`, and only
   for the embed's own problem. The SSE token of an embed visitor opens only
   their own task stream.
5. A submission is checked against the caps (Redis db 2), recorded under the
   embed's problem set (never a course), and sent to the Celery queue `demo`,
   which only `celery-demo` consumes; it runs code on `dind-demo`. The result
   comes back over SSE (a demo stream closes after 600 s with a `timeout`
   event).

All problem types the embed page knows are served (EiPL, Prompt, Debug-fix,
Probeable Code, Probeable Spec and Refute in Python/Java/C, and MCQ). Probes of
Probeable problems and Refute's counterexample tests are started by the app
container and run in the main sandbox (not `dind-demo`), in a separate slot per
gunicorn worker, with their own caps.

## Creating an embed

(Instructors make LTI embeds themselves, with *Canvas link* on the page of
their problem set: [LTI.md](LTI.md#for-instructors).)

Django admin, `https://purplex.org/django-admin/embed/embed/` → **Add**:

| Field | Value |
|---|---|
| Mode | `Anonymous demo`, or `SPLICE` for a SPLICE consumer ([SPLICE.md](SPLICE.md)), or `PrairieLearn` (with a PrairieLearn integration, [PRAIRIELEARN.md](PRAIRIELEARN.md)), or `LTI 1.3` (with an LTI registration, [LTI.md](LTI.md)) |
| Problem | the problem to show (raw id field) |
| Problem set | a set that **contains** that problem. Required for a demo: every submission row needs a problem set. Use a dedicated set linked to no course (for example "Demo embeds"), so demo rows never sit in a course's problem set. Its `reveal_mcq_answers` setting (default on) decides whether an MCQ embed shows the correct answer after a submission |
| Active | on |
| Label | where it is used (notes) |

`public_id` is generated (22 random characters) and shown after saving. The
admin refuses a demo or SPLICE embed without a problem set or with a set
that does not contain the problem.

**Revoking:** untick **Active**. Every token issued for the embed stops
working on its next request, and `/embed/<public_id>/` answers 404.

## Host snippet

Minimal (no script needed):

```html
<iframe src="https://purplex.org/embed/PUBLIC_ID/"
        title="Purplex problem"
        style="width: 100%; height: 560px; border: 0"></iframe>
```

The host must be served over HTTPS (`frame-ancestors https:`). With
`DEBUG=true`, `http://localhost:*` and `http://127.0.0.1:*` are allowed too.

Optional helper (sets the height for you and gives a score event):

```html
<iframe src="https://purplex.org/embed/PUBLIC_ID/" title="Purplex problem"
        style="width: 100%; border: 0"></iframe>
<script src="https://purplex.org/embed.js" async></script>
<script>
  document.addEventListener('purplex:score', function (event) {
    // event.target is the iframe; event.detail = {score, state}
    console.log(event.detail.score, event.detail.state);
  });
</script>
```

### Size and layout

The embed has a **fixed height**: it never grows or shrinks, so nothing on
the host page moves while a visitor works. The problem and the answer input
are on the left, the results on the right, each pane scrolling inside itself;
the results pane is there from the start ("Results appear here."), shows the
grading state, then the feedback. Below 700 px of frame width the two panes
become two tabs, **Problem** and **Results**, and the Results tab opens when
grading finishes. The content uses the frame's full width.

Choosing the height (default **560 px**):

- **The iframe's own height wins.** Set it with the iframe's `height`
  attribute or an inline `style` height. `embed.js` never changes an iframe
  whose height the host set this way; the embed lays itself out in whatever
  height the frame has (keep it at 320 px or more).
- **Or `?height=<px>` in the embed address**
  (`/embed/PUBLIC_ID/?height=700`, a whole number from 320 to 2000; anything
  else means 560). The embed asks the host for that height once, at load,
  with `lti.frameResize`; `embed.js` (and an LMS that honours the message)
  applies it to an iframe that has no height of its own. Without `embed.js`
  or an explicit height the browser's default iframe height (150 px) applies,
  so a host without the helper should always set a height.
- A height set only through a CSS class or stylesheet is not seen by
  `embed.js`, which then sets an inline height that overrides it; use the
  attribute, an inline style or `?height=`.

### Theme

The embed is light or dark following the visitor's system setting
(`prefers-color-scheme`), whatever theme they chose in Purplex itself.
`?theme=light` or `?theme=dark` in the embed address fixes it, for example to
match a host page that is always light: `/embed/PUBLIC_ID/?theme=light`.
Parameters combine: `?theme=dark&height=640`.

### Language

`?lang=<code>` in the embed address sets the language of the embed's
interface: `/embed/PUBLIC_ID/?lang=es`. Codes:

| Code | Language | Review status |
|------|----------|---------------|
| `en` | English | Source strings |
| `es` | Spanish | The app's existing Spanish locale (it already had every string the embed shows) |
| `hi` | Hindi | Machine-drafted 2026-12-19, not yet reviewed by a native speaker |
| `te` | Telugu | Machine-drafted 2026-12-19, not yet reviewed by a native speaker |
| `zh` | Mandarin Chinese (Simplified) | Machine-drafted 2026-12-19, not yet reviewed by a native speaker |
| `mi` | Te Reo Māori | Machine-drafted 2026-12-19, not yet reviewed by a native speaker (the product name, Panga Poroporo, is a native speaker's) |

The `hi`, `te`, `zh` and `mi` folders hold only the strings the embed shows;
each has a README listing the strings the drafter was least sure of. In the
main app (its language switcher already lists these languages) they now give
those strings in that language and English for everything else.

Any other value (a code not in the list, `ES`, `es-MX`), or no `lang`: the
first of the visitor's browser languages that is one of the codes (by its
primary subtag, so a browser set to `es-MX` gets Spanish), else English. The
embed sets `<html lang>` to the language in use before first paint, loads only
that language's strings, and stores nothing (it never reads or writes the
language saved by Purplex itself).

The same language is sent when the visitor's session starts
(`POST /api/embed/session/ {"public_id", "language"}`) and becomes the demo
visitor's `language_preference`, so the AI-written parts of EiPL feedback (the
segment descriptions of the comprehension analysis) come back in that
language. The session endpoint answers 400 (`validation_error`) for a
`language` outside the list; without one the visitor is English. The language
cannot be changed during a visit (the language-preference endpoint is not in
the embed's scope); reopening the embed with another `?lang=` in the same tab
starts a new visitor.

Problem content (title, description, code, hints, test cases) is authored in
one language and is **not translated**: problems have no translation fields.
A Spanish interface around an English problem is expected.

Adding a language: give it a folder in
`purplex/client/src/i18n/locales/<code>/` (an `index.ts` like `es`'s and an
`embed.json`, with every string the embed shows; the
`src/i18n/__tests__/embedLocales.test.ts` test lists any that are missing),
then add the code to `EMBED_LOCALES` (`src/embed/embedLanguage.ts`), to the
list in the first-paint script of `purplex/client/embed.html` (a unit test
checks the two agree) and to `EMBED_LANGUAGES`
(`purplex/embed/services/session_service.py`).

`embed.js` (`purplex/client/public/embed.js`) takes the Purplex origin from
the URL it was loaded from. It uses only messages whose `event.origin` is that
origin and whose `event.source` is an iframe with `src`
`<Purplex origin>/embed/<public_id>/`; other iframes on the page, including
ones whose URL also contains `/embed/` (YouTube, Google Maps, CodePen), are
ignored. A host serving its own copy of the file must name the Purplex origin
in a `data-purplex-origin` attribute
(`<script src="/js/embed.js" data-purplex-origin="https://purplex.org" async>`);
without a known origin the helper does nothing. On a Purplex message it:

- on `lti.frameResize` sets the iframe's height (capped at 2,000 px), unless
  the host set the iframe's height itself (`height` attribute or inline
  `style` height);
- on `SPLICE.reportScoreAndState` dispatches a bubbling `purplex:score`
  `CustomEvent` on the iframe with `detail = {score, state}` (score clamped to
  0..1; `score_token` is copied when present, which phase 1 never sends).

### Messages the iframe sends

Posted to `window.parent` with target origin `*` (the host is unknown; nothing
secret is sent), only when the page is framed
(`purplex/client/src/composables/useEmbedBridge.ts`). Every message has a
fresh `message_id`.

| `subject` | When | Other fields |
|---|---|---|
| `SPLICE.getState` | once at load (before Start); never waited on | — |
| `lti.frameResize` | once, at load (before Start); never again (a PrairieLearn embed may ask for more when its problem does not fit) | `height` (px): `?height=` or 560 |
| `SPLICE.sendEvent` | `loaded`, `submitted`, `graded` | `name`, `data` (`{problem_type}` for loaded/submitted, plus `submission_id` in loaded when a PrairieLearn embed shows an earlier submission again, `{score}` (0..100) for graded) |
| `SPLICE.reportScoreAndState` | after every graded submission | `score` (0..1), `state` = `{v: 1, problem, problem_type, is_correct, completion_status, answer}` ([SPLICE.md, State round-trip](SPLICE.md#state-round-trip)) |

The page accepts exactly one incoming message: a `SPLICE.getState.response`
from `window.parent` whose `message_id` matches its own pending `getState`.
When its `state` is a version 1 state for this problem, the student's last
answer goes back into the untouched answer input, whenever the reply arrives
(SPLICE.md). The message-by-message comparison with the SPLICE specification,
including the one deliberate deviation (`lti.frameResize` without `width`),
is in [SPLICE.md](SPLICE.md#protocol-message-by-message).

## Settings

All are environment variables read in `purplex/settings/base.py`; the full
table with descriptions is in CONFIGURATION.md "Demo queue (embedded demo)".

| Setting | Default | Bounds |
|---|---|---|
| `DEMO_EMBED_ENABLED` | `false` | Everything: while off, `/embed/…` and every `/api/embed/…` endpoint answer 404 and embed tokens are refused |
| `DEMO_CELERY_QUEUE` | `demo` | Queue demo submissions go to; must equal `celery-demo`'s `-Q` |
| `DEMO_QUEUE_MAX_DEPTH` | `50` | New sessions and submissions get 503 while `LLEN demo` on the broker exceeds this (or Redis is down) |
| `DEMO_RETENTION_DAYS` | `30` | Age at which the daily beat task `cleanup.purge_demo_users` hard-deletes a demo account. The notice text says 30 days; change both together |
| `EMBED_TOKEN_SECRET` | derived from `DJANGO_SECRET_KEY` | Token signing key; changing it ends every visitor session. Token lifetime is fixed at 2 h (`EMBED_TOKEN_TTL_SECONDS`) |
| `PRAIRIELEARN_EMBED_ENABLED` | `false` | PrairieLearn embeds ([PRAIRIELEARN.md](PRAIRIELEARN.md)); needs `DEMO_EMBED_ENABLED` too |
| `LTI_EMBED_ENABLED` | `false` | LTI 1.3 embeds ([LTI.md](LTI.md)); needs `DEMO_EMBED_ENABLED`, `LTI_TOOL_BASE_URL` and `LTI_TOOL_PRIVATE_KEY` too |
| `DEMO_SESSIONS_PER_IP_PER_HOUR` | `60` | New visitors per client IP per hour |
| `DEMO_SESSIONS_PER_HOUR` | `200` | All new visitors per hour (bounds user-row growth) |
| `DEMO_SUBMISSIONS_PER_VISITOR` | `30` | Submissions per visitor (24 h) |
| `DEMO_SUBMISSIONS_PER_IP_PER_DAY` | `300` | Submissions per client IP per UTC day |
| `DEMO_DAILY_SUBMISSION_CAP` | `500` | All demo submissions per UTC day; values above 2,000 stop the app from starting |
| `DEMO_PROBES_PER_VISITOR` | `200` | Probes per visitor (24 h) |
| `DEMO_PROBES_PER_IP_PER_DAY` | `600` | Probes per client IP per UTC day |
| `DEMO_DAILY_PROBE_CAP` | `5000` | All demo probes per UTC day |
| `DEMO_MAX_INPUT_BYTES` | `4096` | Size of one answer (request bodies are capped at 16 KB by the scope gate) |
| `DEMO_SSE_MAX_STREAM_SECONDS` | `600` | Lifetime of a demo visitor's result stream |
| `TRUSTED_PROXY_MODE` | `x-forwarded-for` | Where the client IP comes from. Production refuses to start with the demo on and this left at `x-forwarded-for` |

`celery-demo` (config/docker/production.yml) also sets the sandbox limits for
demo code: `DOCKER_POOL_SIZE=2`, `CODE_EXEC_MAX_TIME=3`,
`CODE_EXEC_COMPILE_TIMEOUT=10`, `CODE_EXEC_MAX_MEMORY=128m`,
`CODE_EXEC_MAX_CPU=25`, `RATE_LIMIT_SUBMIT_PER_MINUTE=6`, task limits
300 s / 240 s, `--concurrency=8` (gevent). The containers have CPU/memory
limits: `celery-demo` 1 CPU / 1536 MB, `dind-demo` 1.5 CPU / 2 GB.

A cap that is hit answers 429 with `code: "demo_limit_reached"` and a `limit`
field (`ip_sessions`, `sessions`, `visitor_submissions`, `ip_submissions`,
`daily_submissions`, `visitor_probes`, `ip_probes`, `daily_probes`); the page
shows "Demo limit reached for today." A refused request counts against no cap.
For questions to the client this message replaces the problem's own rule line
("Unlimited questions", ...), and the ask-first reminder is not shown.

## Switching on in production

Nothing here is done without the owner's say-so. Every command runs on the
server in `/opt/purplex` (see the prod deploy notes for access);
`DC="docker compose -f config/docker/production.yml"`.

1. **Confirm the proxy topology** (CONFIGURATION.md "Client IP"): Cloudflare
   proxies `purplex.org`; the host nginx forwards to the container on
   `127.0.0.1:8080/8443`, takes `CF-Connecting-IP` from Cloudflare's ranges
   only and overwrites the header it forwards. Check the deployed
   `/etc/nginx/sites-available/purplex.conf` has both (`sudo nginx -T | grep -n
   'real_ip\|CF-Connecting-IP'`). Do not continue otherwise.
2. **nginx real_ip in the container**: the include in `nginx/nginx.conf` is
   on. After a deploy that changes nginx config:
   `$DC exec nginx nginx -t && $DC exec nginx nginx -s reload`.
3. **`TRUSTED_PROXY_MODE=cloudflare`** in `.env.production`.
4. **`EMBED_TOKEN_SECRET`**: add a fresh random value to `.env.production`
   (for example the output of
   `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`, pasted
   without echoing it into logs or chat).
5. Recreate the services that read the environment:
   `$DC up -d --no-deps app celery celery-beat`.
   Verify step 2/3: the nginx access log's first field shows visitors'
   addresses, and `$DC logs app | grep 'CF-Connecting-IP differs'` is empty
   for ordinary traffic.
6. **Start `dind-demo`** (CD already does steps 6-8 on every deploy, in a step
   allowed to fail; check the deploy log for
   "Demo worker not started" and redo them by hand if needed):
   `$DC up -d --wait dind-demo`
7. **Build the sandbox image in `dind-demo`** (a no-op when cached):
   `$DC run --rm --no-deps -e DOCKER_HOST=tcp://dind-demo:2375 app python manage.py build_sandbox_image`
   and check: `$DC exec -T dind-demo docker images purplex/sandbox`
8. **Start `celery-demo`**: `$DC up -d --no-deps celery-demo`
9. **Verify the demo worker consumes only `demo`** and the main worker does
   not consume it:

   ```bash
   $DC exec -T celery-demo sh -c 'celery -A purplex.celery_simple inspect active_queues -d demo@$HOSTNAME'
   # expect exactly one queue: name 'demo'
   $DC exec -T celery celery -A purplex.celery_simple inspect active_queues
   # expect 'demo@…' with only 'demo', and every other worker with only 'celery'
   ```

10. **Create an embed** in the Django admin (above). Note its `public_id`.
11. **Set `DEMO_EMBED_ENABLED=true`** in `.env.production` and recreate:
    `$DC up -d --no-deps app celery celery-demo celery-beat`. (The app
    refuses to start if step 3 was skipped.)
12. **Smoke test**:

    ```bash
    curl -sI https://purplex.org/embed/PUBLIC_ID/ | grep -i 'frame\|content-security'
    # expect: content-security-policy: frame-ancestors https:   and NO x-frame-options
    curl -sI https://purplex.org/ | grep -i x-frame-options
    # expect: DENY or SAMEORIGIN (unchanged)
    ```

    Then open a real HTTPS host page with the snippet (see the
    [checklist](#manual-browser-checklist)), press Start, submit one correct
    and one wrong answer, and check:
    `$DC logs --since 5m celery-demo | grep 'PIPELINE COMPLETE'` (the task ran
    on the demo worker), `$DC logs --since 5m celery | grep -c 'PIPELINE COMPLETE'`
    unchanged by your submission, and the daily counter
    ([What to watch](#what-to-watch)) went up.

## Switching off

Fast (seconds, keeps the worker for later):

1. `DEMO_EMBED_ENABLED=false` in `.env.production`;
   `$DC up -d --no-deps app celery celery-beat celery-demo`. All embed URLs
   answer 404, embed tokens are refused, nothing new reaches the queue.
2. Or, to stop one embed only, untick **Active** in the admin.

Full (also frees the resources):

3. Wait for the queue to drain (`LLEN demo` is 0, below), then
   `$DC stop celery-demo dind-demo`.
4. Remove leftover sandbox containers (see [Known gaps](#known-gaps)) before
   the next start.

Existing demo accounts stay until the purge removes them; to remove them
sooner, run the purge with a shorter retention (see
[Data handling](#data-handling)).

## What to watch

The Redis password is read inside the container (`REDISCLI_AUTH` from its
`REDIS_PASSWORD`), never typed or printed.

| What | Command | Healthy |
|---|---|---|
| Demo queue depth (waiting, not yet taken by the worker) | `$DC exec -T redis-prod sh -c 'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli -n 0 llen demo'` | 0 most of the time; 503s start above 50 |
| Tasks taken but not finished (all queues) | `$DC exec -T redis-prod sh -c 'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli -n 0 hlen unacked'` | small; `celery-demo` prefetches up to 32 (8 × prefetch 4), which `LLEN` does not show |
| Demo submissions today (cap 500) | `$DC exec -T redis-prod sh -c 'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli -n 2 get demo:subs:$(date -u +%F)'` | well under the cap |
| Demo probes today (cap 5000) | same with `demo:probes:$(date -u +%F)` | |
| New sessions this hour (cap 200) | same with `demo:sessions:$(date -u +%Y-%m-%dT%H)` | |
| Busiest addresses today | `$DC exec -T redis-prod sh -c 'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli -n 2 --scan --pattern "demo:subs:ip:*:$(date -u +%F)"'` then `get` each | none near 300 (`DEMO_SUBMISSIONS_PER_IP_PER_DAY`) unless it is a classroom |
| Demo user count | `$DC exec -T app python manage.py shell -c "from purplex.users_app.models import UserProfile as P; print(P.objects.filter(account_kind='demo').count())"` | grows by at most 200/hour; drops after each daily purge |
| Containers on `dind-demo` | `$DC exec -T dind-demo docker ps -a --format '{{.Names}} {{.Status}}'` | 2 (the pool) while `celery-demo` runs; more means leftovers |
| Demo worker alive | `$DC ps celery-demo` (healthcheck pings `demo@<host>`) | `healthy` |
| Cap hits and guard refusals | `$DC logs --since 1h app \| grep -E 'Demo cap .* reached\|Demo queue\|Demo caps unavailable'` | few |
| Purge ran | `$DC logs --since 25h celery \| grep 'Demo purge'` | one line a day when anything was due |

Every counter key (Redis db 2, prefix `demo:`):

| Key | TTL |
|---|---|
| `demo:sessions:ip:<ip or /64>:<YYYY-MM-DDTHH>` | 2 h |
| `demo:sessions:<YYYY-MM-DDTHH>` | 2 h |
| `demo:subs:user:<user_id>` | 24 h |
| `demo:subs:ip:<ip or /64>:<YYYY-MM-DD>` | 48 h |
| `demo:subs:<YYYY-MM-DD>` | 48 h |
| `demo:probes:user:<user_id>` | 24 h |
| `demo:probes:ip:<ip or /64>:<YYYY-MM-DD>` | 48 h |
| `demo:probes:<YYYY-MM-DD>` | 48 h |

Dates and hours are UTC. IPv6 addresses are counted per /64
(`2001:db8:1:2::/64`).

## Burst test

`scripts/embed_burst.py` simulates a classroom: N visitors arrive over a time
window, each starts a session, accepts the notice, and submits M answers one
after another (waiting for the graded result over SSE, then thinking for a
random 0..`--think` seconds). It reports latency percentiles, every response
status with its error code, and `LLEN demo` sampled every second. It is for a
**local** stack only.

### How it was run (2026-12-19)

- Throwaway Postgres database and Redis container (port 6390), migrated and
  seeded with `create_test_users`, `seed_e2e_data`, `seed_e2e_embeds` (which
  has a Java Debug-fix embed `e2e-java-debugfix` for this test).
- A local `docker:24-dind` container standing in for `dind-demo`, with the
  production limits (`--cpus 1.5 --memory 2g`), holding `purplex/sandbox:2`.
- The demo worker exactly as `celery-demo` runs it (`-Q demo -n demo@%h
  --pool=gevent --concurrency=8`, the environment listed under
  [Settings](#settings), `DOCKER_POOL_ENABLED=true`), pinned to one CPU with
  `taskset -c 0` to approximate its 1-CPU limit, pointed at the local dind.
- Django `runserver --noreload` (not gunicorn, no nginx) with
  `DEMO_EMBED_ENABLED=true`, `CELERY_EAGER=false`, mock OpenAI, all demo caps
  at their production defaults.
- Distinct client addresses: `--distinct-ips` sends a per-visitor
  `X-Forwarded-For`, which the development default
  `TRUSTED_PROXY_MODE=x-forwarded-for` honours. Production refuses that mode
  with the demo on, so this cannot be used against production. Counters were
  reset between runs.
- Host: 20 cores. Debug-fix answers were correct (all graded `is_correct`).

```bash
python scripts/embed_burst.py --embed e2e-debugfix --visitors 40 --submissions 3 \
    --window 120 --distinct-ips --broker redis://localhost:6390/0
```

### Results

Grading latency is submit → final SSE event. Session and submit (202) latency
stayed at p95 ≤ 0.2 s in every run. Every run had 0 × 503 and 0 × 429 except
the shared-address run.

| Run | Pool | dind CPUs | Graded p50 / p90 / p95 / max | Max `LLEN demo` | Took |
|---|---|---|---|---|---|
| Python, 40 × 3 over 120 s, think ≤ 20 s | 2 | 1.5 | 0.5 / 0.6 / 0.7 / 1.1 s | 0 | 143 s |
| Java, 40 × 3 over 120 s, think ≤ 20 s | 2 | 1.5 | 4.4 / 6.9 / 8.1 / 9.2 s | 2 | 151 s |
| Python, 40 × 3 arriving within 10 s, think ≤ 5 s | 2 | 1.5 | 2.0 / 2.8 / 3.1 / 3.9 s | 10 | 22 s |
| Java, 40 × 3 arriving within 10 s, think ≤ 5 s | 2 | 1.5 | 28.5 / 31.1 / 31.7 / 34.2 s | 31 | 100 s |
| Java spike, as above | 4 | 1.5 | 29.3 / 31.7 / 32.0 / 33.6 s | 31 | 102 s |
| Java spike, as above | 2 | 3 | 17.9 / 20.5 / 20.9 / 22.4 s | 30 | 70 s |
| Java spike, as above | 4 | 3 | 12.3 / 14.3 / 14.7 / 15.2 s | 27 | 51 s |
| Python, 40 × 3 over 120 s, **one shared address** | 2 | 1.5 | 0.5 / 0.6 / 0.6 / 1.1 s | 0 | 113 s |

Shared-address run: 19 sessions succeeded and 21 got
`429 demo_limit_reached` (`ip_sessions`): the script's own first session plus
19 visitors reached the 20-per-hour cap.

### What the numbers imply

- **Pool size 2 is enough for a classroom that arrives over a couple of
  minutes**, in Python and in Java: no queueing worth the name, every result
  within 10 s.
- **A Java class that all presses Submit at once queues**: about 1.3 Java
  gradings per second at the production limits, so 120 submissions take
  ~100 s and visitors wait ~30 s. Python spikes clear in ~20 s.
- **The bottleneck is `dind-demo`'s CPU limit, not the pool size**: pool 4 at
  1.5 CPUs changed nothing; doubling the CPUs to 3 cut the wait by ~40 %
  with pool 2 and ~57 % with pool 4. If Java spikes matter, raise
  `dind-demo`'s `cpus` first, then `DOCKER_POOL_SIZE` (memory: 4 × 128 MB
  fits in 2 GB). Measure on the production host first; it is not this one.
- **The queue guard never fired**: `LLEN demo` peaked at 31, under 50. The
  worker had already taken up to 32 more (prefetch), so the guard trips only
  when ~80 tasks are backed up; at 1.3/s that is about a minute of Java work.
  Lower `DEMO_QUEUE_MAX_DEPTH` if visitors should be refused rather than wait
  longer than that.
- **Caps**: a 40 × 3 class uses 120 of the 500 daily submissions; four such
  classes a day exhaust it.
- **A classroom behind one NAT address shares the per-IP caps**: 60 new
  visitors per hour and 300 submissions per day for the whole room. That fits
  one class of about 40; raise `DEMO_SESSIONS_PER_IP_PER_HOUR` and
  `DEMO_SUBMISSIONS_PER_IP_PER_DAY` for a larger one. The burst test's
  shared-address run used the earlier defaults (20 and 100) and had 21
  sessions refused. Not measured (no nginx locally) but visible in `nginx/sites-available/app.conf`:
  `limit_conn addr 10` applies to `/api/` including the SSE streams, so more
  than 10 simultaneously open result streams from one address get 503 from
  nginx during a Java spike.

## Known gaps

- **Leftover containers on `dind-demo` are never pruned.** The hourly
  `cleanup.prune_orphaned_containers` task runs on the default worker, which
  talks only to `dind`. A `celery-demo` that is killed or restarted leaves its
  pool containers running on `dind-demo` (seen locally after stopping the
  worker). Remove them by hand with the worker stopped:

  ```bash
  $DC stop celery-demo
  $DC exec -T dind-demo sh -c 'docker ps -aq --filter label=purplex-pool=true | xargs -r docker rm -f'
  $DC exec -T dind-demo docker container prune -f
  $DC up -d --no-deps celery-demo
  ```

- **CD rollback reuses `:latest`.** The rollback step checks out the previous
  commit and runs `up -d`, but the images are the newly pulled `:latest`, so
  the new code keeps running; migrations are not reversed; services the old
  compose file does not know (`celery-demo`, `dind-demo` when rolling back
  past their introduction) keep running as orphans, and a rollback to a
  commit that has them starts `celery-demo` without the image-build step. To
  stop the demo during an incident, switch it off as above.
- **Counters can be evicted.** `redis-prod` runs with
  `--maxmemory 2gb --maxmemory-policy allkeys-lru`; under memory pressure the
  `demo:*` counters (and broker lists) can be evicted, which resets the caps
  (they fail open, not closed). Watch Redis memory while the demo is on.
- **Notice text vs. retention.** The notice says "deleted after 30 days"
  (`src/i18n/locales/*/embed.json`); changing `DEMO_RETENTION_DAYS` does not
  change it.
- **Each 401 creates a new demo user.** When a token expires (2 h) or an embed
  is deactivated and reactivated, the page starts a new session, which counts
  against the session caps and creates another account.
- **Real Safari is covered only by the checklist below**; WebKit runs in
  Playwright (`embed-webkit`) but not per PR.

## Data handling

What one demo visitor creates:

- an `auth_user` row (`demo_<hex>`, `<uuid>@demo.invalid`, no usable
  password) and a `UserProfile` (`account_kind="demo"`,
  `firebase_uid="demo:<uuid>"`);
- one `UserConsent` row (`AI_PROCESSING`, method `in_app`, with the client IP)
  per Start;
- submissions (with test runs, hint activations, variations, segmentation,
  feedback) recorded under the embed's problem set, `UserProgress` and
  problem-set progress rows, and `ActivityEvent` rows;
- Redis: the cap counters above (with client IPs in the key, ≤ 48 h), the
  submission context (2 h), Celery results (db 1, about a day at most), probe
  budgets and history for Probeable problems;
- log lines (username, task ids) and nginx access log lines (IP).

The AI service receives the answer text of AI-graded types (EiPL, Prompt,
Probeable Spec), as the notice says.

**Purge.** The beat task `cleanup.purge_demo_users` runs daily and
hard-deletes every demo account whose `date_joined` is older than
`DEMO_RETENTION_DAYS` (30): submissions and their children, progress rows, the
profile and the user. Nothing is anonymised or kept for research; Firebase is
never called. Each account is purged in its own transaction; failures are
logged and retried the next day. To purge sooner by hand (for example after
switching off):

```bash
$DC exec -T app python manage.py shell -c "from purplex.users_app.services.data_deletion_service import DataDeletionService as D; ids = D.get_demo_user_ids_to_purge(0); [D.purge_demo_user(i) for i in ids]; print(len(ids))"
```

**What the purge leaves behind**, by design or because nothing removes it:

- `UserConsent` rows with the user set to NULL (the append-only consent
  trail), **including the visitor's IP address**, indefinitely;
- `ActivityEvent` rows with the user set to NULL (a database trigger blocks
  DELETE);
- Redis entries until they expire, log files until rotated, backups until
  they age out.

**Research export.** Exports and the admin submission lists exclude demo
accounts (`SubmissionRepository._exclude_demo`; `include_demo` defaults to
false), and research export includes only users whose latest `RESEARCH_USE`
consent is a grant, which demo visitors never give. Rows left without a user
after the purge have no verifiable consent and are not exported. Instructor
analytics exclude demo accounts too.

## Manual browser checklist

Automated coverage: Chromium and Firefox (third-party cookies blocked) per PR
in `e2e/embed/` (host profiles `demo` and `splice-mock`), WebKit not per PR. Do these by hand before switching on and
after any change to the embed page, on a **real foreign-origin HTTPS host
page** (not purplex.org), for example a GitHub Pages or any static HTTPS site
you control, holding the snippet with `embed.js` and a listener that writes
`purplex:score` details onto the page.

For every browser below, check:

1. The iframe renders the notice (no "refused to connect" frame, no blank
   frame). DevTools on the iframe: no `X-Frame-Options`, CSP
   `frame-ancestors https:`.
2. Start → problem loads. Network: requests carry
   `Authorization: Embed …`; **no cookies** are sent or set by purplex.org.
3. Submit a wrong answer, then a correct one: feedback appears, the host
   page shows two `purplex:score` events (scores below 1 and exactly 1).
4. The iframe keeps one height from the notice to the results (560 px with
   `embed.js` and no height of its own; the host's height otherwise), the
   host page below it never moves, the results appear beside the problem (or
   in the Results tab of a frame narrower than 700 px), the panes scroll
   inside themselves, and nothing scrolls sideways. The theme follows the
   system setting, or `?theme=`.
5. Reload the host page: the notice shows again. After Start, the same
   visitor continues (caps and history carry over) if storage works, or a
   new visitor starts if storage is blocked; never an error.
6. Leave the tab for a while, come back, submit again: works (the page renews
   its session on a 401).
7. Console: no errors from the iframe other than expected blocked-storage
   warnings.

Browser-specific:

- **Safari, macOS (latest)**: default settings ("Prevent cross-site
  tracking" on). Also in a Private window. Look for: `sessionStorage` blocked
  or partitioned (step 5 behaviour), the SSE result arriving (no endless
  "grading"), Ace editor typing and selection inside the iframe.
- **Safari, iOS (latest, real device)**: same as macOS, plus: the on-screen
  keyboard does not push the editor out of view or resize the frame;
  tapping into the editor focuses it; rotating the device re-sizes the frame;
  the notice's Start button is reachable without zooming.
- **Firefox, Enhanced Tracking Protection set to Strict**: storage is
  partitioned per top-level site; check steps 2 and 5, and that the host's
  `purplex:score` listener still fires.
- **Chrome with third-party cookies blocked** (`chrome://settings/cookies`):
  quick pass of steps 1-3.
- **An `http://` host page**: the frame must be refused (only HTTPS hosts may
  frame a demo embed).
- **A deactivated embed** (untick Active): an already open page's next action
  shows an error message, not a broken page; reloading the host shows
  Purplex's 404 in the frame.
