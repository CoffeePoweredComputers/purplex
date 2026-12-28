# SPLICE embeds

A **SPLICE embed** is a Purplex problem framed by a SPLICE consumer: an
interactive textbook, course page or LMS plugin that speaks the
[SPLICE iframe protocol](https://cssplice.org/slcp/iframe-protocol-specification.html)
(for example Runestone and PreTeXt books). It is **practice only**: SPLICE
gives Purplex neither a signed student identity nor a way to sign a score, so
a score sent to a SPLICE host is for the student's practice, not for credit
(credit goes through PrairieLearn, later also through LTI; #137).

Everything here builds on the anonymous demo embed
([EMBED.md](EMBED.md)): same page, same token, same caps, same `demo` queue
and worker, same notice, same 30-day purge. It is off unless
`DEMO_EMBED_ENABLED=true`; there is no separate setting.

- [What differs from a demo embed](#what-differs-from-a-demo-embed)
- [Protocol, message by message](#protocol-message-by-message)
- [State round-trip](#state-round-trip)
- [Creating a SPLICE embed](#creating-a-splice-embed)
- [Testing](#testing)
- [Catalog listing](#catalog-listing)

---

## What differs from a demo embed

| | Demo embed | SPLICE embed |
|---|---|---|
| `Embed.mode` | `demo` | `splice` |
| Who may frame `/embed/<public_id>/` | any `https:` page | any `https:` or `http:` page |
| Visitor account | throwaway, `account_kind="demo"` | the same |
| Caps, queue, notice, consent, purge | demo | the same |

**Why `http:` too.** SPLICE consumers include books previewed over plain
HTTP, and the SPLICE catalog's own check frames the page from an `http://`
page (CSSPLICE/splice-catalog, `src/public/iframeValidator.html`): with
`frame-ancestors https:` the browser refuses the frame, no message arrives,
and the check fails. The page holds no secret a framing page could read
(the visitor token stays in the iframe's own storage), so the risk is the
same clickjacking exposure an `https:` host already has. Demo embeds stay
HTTPS-only. Decided by the implementer; the owner may revert it by setting
the mode back to `demo` (the catalog check then fails).

**Why no `splice` account kind.** `UserProfile.account_kind` has a `splice`
value, unused. A SPLICE visitor is anonymous exactly like a demo visitor: the
host's `user_id` in `SPLICE.getState.response` is optional, opaque and
unsigned, so Purplex cannot know who the student is. Keeping
`account_kind="demo"` keeps every existing safeguard without new code:
research export and instructor analytics exclude the account, and the daily
purge deletes it after 30 days. A distinct kind would need each of those
extended and would mark a difference that does not exist. The embed's mode
is recorded in the visitor token (`scope.mode`), not in the account.

## Protocol, message by message

Checked against the specification on 2026-12-19
(`purplex/client/src/composables/useEmbedBridge.ts`). The iframe posts every
message to `window.parent` with target origin `*` and a fresh `message_id`
(`crypto.randomUUID()`).

| Message | Specification | Purplex | Notes |
|---|---|---|---|
| `SPLICE.getState` (iframe → host) | `subject`, `message_id`, optional `domain_id`, `content_id`; call it at load "even if you are not interested", so the host knows the element is ready | sent once at load, before Start, `subject` + `message_id` only | Without `domain_id`/`content_id` the host keys the state by the iframe URL, as the specification says. Anything after the path (`?theme=`, `?height=`) is part of that URL, so keep one address per placement |
| `SPLICE.getState.response` (host → iframe) | same `message_id`; `state` (null when the host keeps none); optional `user_id`, `context_id`, `user_model`; optional `error` {`code`, `message`} | accepted only from `window.parent` and only with the pending request's `message_id`; `state` used when it is an object, or a JSON string (some hosts store state as text); `null` or `error` mean no state | `user_id`, `context_id`, `user_model` are ignored (unsigned). Never waited on: the page works the same without a reply |
| `SPLICE.reportScoreAndState` (iframe → host) | `score` 0..1, `state` (any object) | after every graded submission: `score` = Purplex score / 100, `state` as below | Never sent on load or on restore, so a host never records a score the student did not just earn |
| `SPLICE.sendEvent` (iframe → host) | `name`, `data`, optional `error` | `loaded` (`{problem_type}`), `submitted` (`{problem_type}`), `graded` (`{score}`, 0..100) | |
| `lti.frameResize` (iframe → host) | `height`, `width` | once at load: `height` only | **Deliberate deviation**: no `width`. The embed fills whatever width the host gives it; a width would invite a host to pin the frame to a pixel width. Canvas's `lti.frameResize` takes `height` alone too |

The reference library `splice-iframe.js` wraps `state` in a map keyed by
"location" (one per activity on the page). Purplex does not use that library
and sends its own state object; hosts store it opaquely and hand it back
unchanged, so that difference is invisible to them.

## State round-trip

`purplex/client/src/embed/embedState.ts`. Version 1, a flat object:

```json
{
  "v": 1,
  "problem": "sum-to-n",
  "problem_type": "debug_fix",
  "is_correct": true,
  "completion_status": "complete",
  "answer": "def sum_to_n(n): ..."
}
```

| Field | Meaning |
|---|---|
| `v` | State version, `1`. A different version is ignored on restore |
| `problem` | The embed's problem slug. A state of another problem is ignored (an embed may be re-pointed) |
| `problem_type` | Must match too |
| `is_correct`, `completion_status` | Summary of the grade the student was shown |
| `answer` | The answer the student submitted, or `null` (see below) |

**What it never holds**: the visitor token or any credential, test cases or
expected outputs, feedback, the reference solution, the correct option of an
MCQ. Only what the student typed or picked, and the summary of their grade.
At most a few KB: `answer` is dropped (`null`) above 4,096 bytes, the API's
own limit for a demo answer (`DEMO_MAX_INPUT_BYTES`).

**Restore** (`EmbedProblem.vue`): when a version 1 state for this problem
arrives, before or after the problem has rendered, its `answer` goes into
the answer input, provided the student has not submitted yet and the input
is untouched (empty, or the starting code of a Debug-fix problem). Nothing
else is restored: no feedback, no score, no hints; the host keeps the score.

| Type | Restored answer |
|---|---|
| EiPL, Prompt, Probeable Spec | the explanation text |
| Debug-fix (Python, Java, C), Probeable Code | the code |
| MCQ | the selected option(s) |
| Refute | nothing (`answer` is `null`): a counterexample must be re-tested in the page before it can be submitted |

A restored answer belongs to a new visitor when the browser has lost the
iframe's `sessionStorage` (another tab, a new browser session); caps and
probe history start again, the answer does not.

## Creating a SPLICE embed

As a demo embed ([EMBED.md, Creating an embed](EMBED.md#creating-an-embed)),
with **Mode** `SPLICE`. The problem set rules are the same. Host snippet: a
plain iframe, as SPLICE hosts frame content; `embed.js` is not needed (it
does not answer `SPLICE.getState`, the host does).

```html
<iframe src="https://purplex.org/embed/PUBLIC_ID/" title="Purplex problem"
        style="width: 100%; height: 560px; border: 0"></iframe>
```

## Testing

- **Unit/integration** (`pytest`): a SPLICE embed starts sessions with a
  demo account, is denied every URL outside the allowlist
  (`tests/integration/test_embed_url_denial.py`, both modes), routes
  submissions to the `demo` queue, sends `frame-ancestors https: http:`
  (demo: `https:`), and answers HEAD (`tests/unit/test_embed_framing.py`).
  `tests/unit/test_splice_catalog_entry.py` checks the catalog entry file.
- **Vitest**: `embedState.test.ts` (shape, limits, every rejected state),
  `EmbedProblem.test.ts` (restore before and after render, never over the
  student's input), `useEmbedBridge.test.ts` (JSON-string state, `null`).
- **Playwright** (`e2e/embed/splice.spec.ts`, projects `embed` and
  `embed-firefox`), with the host profile `splice-mock`
  (`e2e/embed/host/splice-mock.html`), a SPLICE consumer that answers
  `getState`, stores `reportScoreAndState` in its own `localStorage` and
  replays it: submit, check the stored state, reload, the code is back; a
  `getState` reply held until after Start is applied then.
- **Catalog check, local stand-in** (`e2e/embed/host/splice-validator.html`):
  applies the catalog's rule (a message whose text contains "splice" within
  8 s of load, without interaction) to `/embed/e2e-splice-debugfix/`.

**The catalog's own validator was not run.** It runs inside the catalog's
Docker stack (Node app, MySQL, Meilisearch, a headless Chrome reached at
`ws://chrome:3000`) and is triggered by an upload, which needs a contributor
account. The local stand-in applies the same rule; the HEAD/GET checks are
covered by the framing tests. Running the real stack against a local Purplex
is possible but was not attempted.

## Catalog listing

Nothing has been submitted. The catalog is the SPLICE portal's content
catalog at https://splice.cs.vt.edu/catalog/ (source:
https://github.com/CSSPLICE/splice-catalog). Steps for the owner, after the
embed is live in production:

1. **Switch the demo on** in production ([EMBED.md, Switching on in
   production](EMBED.md#switching-on-in-production)) and create one embed
   per problem to list, **Mode** `SPLICE`. Note each `public_id`.
2. **Check each address** from outside: `https://purplex.org/embed/PUBLIC_ID/`
   answers 200 to GET and HEAD, and the response carries
   `content-security-policy: frame-ancestors https: http:`.
3. **Fill in** [`splice-catalog-entry.json`](splice-catalog-entry.json), one
   object per embed (copy the object for more): replace every `REPLACE`
   value (`public_id` in `iframe_url`, `persistentID` and `protocol_url`;
   `author`; `institution`), and adjust `keywords`,
   `features` and `programming_language` to the problem (`"Java"`, `"C"`).
   The drafted `title` and `description` are for the demo set's EiPL
   problem `demo-sum-of-squares` ("Code Reading A", from
   `seed_demo_set_data`); rewrite them for any other problem, and do not
   name what the function computes, since students may read the listing.
   Add `"license"` if the problems have one. `catalog_type` stays
   `"SLCItem"` (the catalog's sample data says `SLCItemCatalog`, but the
   upload only picks items with `"SLCItem"`). `persistentID` is what the
   catalog matches on: uploading again with the same value updates the
   entry. Run `pytest tests/unit/test_splice_catalog_entry.py` on the filled
   file.
4. **Get a contributor account**: the upload page needs the catalog's
   contributor role; the instructions page does not say how to get one, so
   ask the SPLICE team (cssplice@gmail.com, listed on the portal).
5. **Upload** the file at https://splice.cs.vt.edu/upload/ (instructions:
   https://splice.cs.vt.edu/instructions/). The catalog validates the
   metadata, checks the address answers, and runs its iframe check; the
   review page shows the result per item. From the catalog's source
   (`ReviewController.ts`), only metadata errors keep an item from being
   saved; whether a failed iframe check holds up a listing in review is not
   documented (inferred, not observed).
6. **Check the listing** in the catalog and frame it from one real SPLICE
   host (a Runestone or PreTeXt page) through the
   [manual checklist](EMBED.md#manual-browser-checklist): reload the host
   page after a submission and the answer must come back.
