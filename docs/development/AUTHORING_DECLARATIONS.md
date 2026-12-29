# Authoring Declarations

Each problem type declares its authoring panel on its backend handler, in
`AUTHORING`, beside `SUPPORTED_LANGUAGES`. `GET /api/activity-types/` serves it
under `authoring`. The authoring panel
(`purplex/client/src/components/admin/authoring/`) is drawn from it, for every
type and for admins and instructors alike.
[ADMIN_PANEL_GUIDE.md](./ADMIN_PANEL_GUIDE.md) describes the panel itself.

It is not a form builder. A name in a declaration stands for one hand-written
frontend component. The declaration says which components a type uses, in what
order, and which API fields each one holds.

## Declaring a type

```python
from ..authoring import (
    BASICS, COMPLETION_FIELDS, SYSTEM_FIELDS, TESTS, Authoring, Tab, function_pane,
)

class DebugFixHandler(ActivityHandler):
    SUPPORTED_LANGUAGES = ("python", "java", "c")

    AUTHORING = Authoring(
        pane=function_pane(width=560),
        tabs=(
            BASICS,
            TESTS,
            Tab(
                "bug",
                needs=("reference", "tests"),
                fields=("buggy_code", "bug_hints"),
                required=("buggy_code",),
            ),
        ),
        checks=("tests_catch_bug",),
        not_authored={**SYSTEM_FIELDS, **COMPLETION_FIELDS},
    )
```

- `pane`: what stays visible beside the tabs: a slot, its starting width in
  pixels, an optional foot, and the parts the author fills in there.
  `hidden=True` opens the editor with the pane hidden (Prompt); the author can
  show it.
- `tabs`: in the order an author fills them in.
- `needs`: what a part or tab builds on, by name. It may only name something
  declared before it. Problem type and language are not listed: everything
  builds on them.
- `fields`: names of admin-serializer fields. Each field has one home.
- `required`: the fields that must always be filled in before saving. A rule
  that depends on another field (a Prompt image needs an address) belongs to
  the section component.
- `checks`: advice for the author. A check never blocks saving.
- `not_authored`: fields the API accepts and the panel leaves alone, each with
  the reason.

## Vocabulary

Defined in `purplex/problems_app/handlers/authoring.py`.

| Kind | Names |
|---|---|
| Sections (tabs) | `basics`, `tests`, `hints`, `levels`, `stimulus`, `bug`, `probes`, `claim`, `question` |
| Pane slots | `function` (parts `signature` and `reference`), `student_preview` |
| Pane feet | `claim_check`, `try_question` |
| Checks | `claim_can_fail`, `tests_catch_bug` |

`hints` has no fields: hints are saved by their own request, not by the
problem serializer. Adding a name means adding its component
([how](./ADMIN_PANEL_GUIDE.md#adding-a-section)).

## What CI checks

- An unknown name, a `needs` that points forward (so also any cycle), a field
  with two homes or a `required` field outside `fields` raises `ValueError`
  when the handler is imported.
- `tests/unit/test_authoring_declarations.py`: every writable field of the
  type's admin serializer is declared, and every declared field exists. **After
  adding a serializer field, give it to a tab or list it in `not_authored`.**
- `tests/integration/test_activity_types_api.py`: the served entry of each type
  equals `tests/integration/snapshots/activity_types/<type>.json`. The failure
  message prints the new entry to paste.

The declaration also decides what a save sends: `test_cases` only for a type
with a `tests` tab, and the hints request only for one with a `hints` tab.

## Declaring a language

A `Language` sets `signature_form` (`SignatureForm` in `languages/base.py`),
built from the same tables its `render_signature` uses.
`GET /api/programming-languages/` serves it under `authoring`:

| Key | Holds |
|---|---|
| `signature` | Templates of the header and of a parameter per type, return types, short type names, reserved words |
| `literals` | How true, false, null, lists and non-finite numbers are written, read off `format_value` |
| `stub` | Template of a starter function |

A template is plain text. Replace the named tokens (`{name}`, `{params}`,
`{returns}`, `{signature}`, `{comment}`); every other brace is code.
`tests/unit/test_language_authoring.py` checks that a signature written from
the served data equals the one the server renders.

## What stays in the frontend

- The components, their look and their translated texts.
- Checks while typing, and what each named check does.
- Escaping of strings, parsing of typed values and placeholders in test cells.
- The 32-bit range of `int` in Java and C, and C's clash between a parameter
  and a generated length name. The server checks both on save.
