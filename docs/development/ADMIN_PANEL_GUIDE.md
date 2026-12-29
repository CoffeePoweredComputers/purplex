# The Authoring Panel

Instructors and admins write problems of every type in one panel: a pinned pane
beside numbered tabs. What a type shows there is declared on its backend
handler, see [AUTHORING_DECLARATIONS.md](./AUTHORING_DECLARATIONS.md). This
page is about the frontend that draws it. No type has an editor of its own.

## Where things are

Under `purplex/client/src/`:

| Path | Holds |
|---|---|
| `components/content/ProblemEditorShell.vue` | The page: loading, saving, deleting, leaving with unsaved changes. The same for admins and instructors |
| `components/admin/authoring/AuthoringPanel.vue` | The panel of a declaration |
| `components/admin/authoring/registry.ts` | The component of each declared name |
| `components/admin/authoring/sections/` | One component per tab |
| `components/admin/authoring/panes/` | The pinned panes and what can be at their foot |
| `components/admin/authoring/parts/` | Pieces that several of them use |
| `components/admin/authoring/authoring.css` | Shared classes (`au-*`), all under `.authoring` |
| `composables/admin/useProblemEditor.ts` | The problem: loading, the payload of a save, running code |
| `composables/admin/use*.ts` | The fields of a feature: tests, hints, levels, a type's own settings |
| `composables/admin/problemTypeHandlers.ts` | Which of those a type loads and saves |
| `composables/admin/authoringRules.ts` | What is missing or wrong in each step, and what blocks a save |
| `composables/admin/useAuthoringState.ts` | The open tab, the state of each step, what may be out of date, the pane |
| `composables/admin/useReferenceRunner.ts` | Runs of the reference solution |

Only the open tab is mounted. Everything the author wrote is therefore in a
composable, not in a component.

## Rules every section keeps

- **An unchanged save changes nothing.** A stored value is sent only once the
  author changed it, because the browser cannot write every value back (JSON has
  no 2.0). The composable keeps what was stored, and `markSaved()` replaces it
  after a save.
- **What is stored can always be saved.** A rule that is stricter than the
  server blocks a save only after the author edited that field.
- **Save is never just dead.** It is `aria-disabled` while something blocks it,
  and lists what is missing. Choosing an entry goes to the field, by the
  `focusId` of the issue, which is the DOM id of the control.
- **The server's messages are shown at the field**, from
  `editor.serverErrors`, until that field changes.
- Texts are in `admin.authoring.*` in `i18n/locales/<locale>/admin.json`, in all
  six languages. Colors come from the theme variables.

## Adding a section

A section is only needed when a type has fields that no existing one can hold.

1. Backend: add the name to the sections in
   `purplex/problems_app/handlers/authoring.py` and use it in a `Tab`.
2. `components/admin/authoring/types.ts`: add it to `SectionName`. TypeScript
   then asks for the component in `registry.ts`.
3. Write the component in `sections/`. It gets two props, `editor`
   (`UseProblemEditorReturn`) and `authoring` (`UseAuthoringStateReturn`).
4. Keep its fields in a composable, created in `useProblemEditor`. Give it
   `loadConfig`, `getConfigForApi`, `markSaved` and `reset`, and list it where
   the others are: `reset()`, the `markSaved()` calls after a save, and
   `snapshot()` for text that is not a value yet.
5. `authoringRules.ts`: add the declared required fields to `EMPTY`, and where
   needed what is wrong (`STEP_RULES`), whether the author began (`STARTED`) and
   the text of a finished step (`READY_TEXT`), or a reason that it is not
   finished which does not block a save (`VERDICTS`).
6. `useAuthoringState.ts`: add its content to `contentOf`, which tells when it
   may be out of date. A section with a value per parameter must also follow the
   signature, in `insertParameter` and `removeParameter`.
7. Add its texts: `sections.<name>`, `fields.<field>` and its own.

A pane or a foot works the same way, with `PANE_COMPONENTS` and
`FOOT_COMPONENTS`.

## Test ids

| Id | Is |
|---|---|
| `authoring-tab-<section>`, `authoring-section-<section>` | A tab, and what it opens |
| `authoring-field-<api field>` | The control of a field |
| `authoring-missing-<api field>` | Its entry in the list beside Save |
| `authoring-save`, `authoring-save-status` | Save, and what is said beside it |
| `authoring-pane`, `authoring-pane-show`, `authoring-pane-hide` | The pinned pane |
| `test-<row>-input-<i>`, `test-<row>-expected` | A test |
| `call-<row>-input-<i>`, `call-<row>-return` | A call shown to students (Prompt) |
| `run-<run>-line-<line>-text`, `-type` | A line of a terminal session (Prompt) |
| `option-<i>-text`, `-correct`, `-explanation`, `-remove` | An option (MCQ) |
| `preview-answering`, `preview-result`, `student-preview` | What students see (MCQ) |

`e2e/helpers/authoring.ts` has functions for the common steps.

## Tests

- Vitest: `components/admin/authoring/__tests__/`. `panel.ts` mounts the panel
  from the declarations the backend serves (its test snapshots).
- Playwright: `e2e/instructor/authoring-<type>.spec.ts` for writing a problem,
  and `test-case-round-trip.spec.ts` for saving a stored one unchanged.

## Related documentation

- [NEW_PROBLEM_TYPE_GUIDE.md](./NEW_PROBLEM_TYPE_GUIDE.md): a whole new type
- [JAVA_C_PROBLEMS.md](./JAVA_C_PROBLEMS.md): problems in Java and C
