# Te Reo Māori (mi): embed strings

Machine draft (2026-12-19). It has not been reviewed by a native speaker.

## Scope

This folder has only the strings the embed (`/embed/<public_id>/`) can show:
the set that `src/i18n/__tests__/embedLocales.test.ts` traces from
`src/embed-main.ts` (282 keys on 2026-12-19, plus the 12 strings of the
PrairieLearn embed's consent and launch screens, added when that merged).
Every other key falls back to English (vue-i18n `fallbackLocale`).
`admin.json` has one string, the note about the Refute claim predicate in Java
and C problems, and `auth.json` holds only the four consent strings the
PrairieLearn screen reuses; the files mirror `../es/` so the locale loads like
any other.

Placeholders (`{count}`), the escaped braces in `problems.probe.invalidType.dict`
and `.array`,
and code words (`true`, `false`, `dict`, `list`, `Python`, `Python Tutor`,
`ESC`, `Escape`, `URL`, `AI`) are kept as in English. No string may contain the
at-sign (vue-i18n linked-message syntax, issue #120).

The product name in Te Reo Māori is **Panga Poroporo** (`src/i18n/brand.ts`);
no embed string names the product today. The old `locales/mi` files on
`release/v1.0.0` were not used for terms.

## Style: code-mixed on purpose

The owner asked for code-mixing, without made-up words for technical ideas.
So everyday words are in te reo (tīmata, kati, whakakore, e uta ana, tō
whakautu, ngā hua, tika / hē, whakamātau, kōwhiri, tirohia, rapanga) and
technical or platform terms stay in English inside te reo sentences: code,
function, input, output, test, test case, bug, debug, debugger, argument,
positional argument, error, submit, submission, hint, prompt, probe, oracle,
client, claim, counterexample, score, grading, feedback, segment, abstraction,
specification, implementation, algorithm, logic, dialog, tab, menu, editor,
terminal, server, draft, admin panel, demo, component. Hint-type and
problem-type names stay in English.

A reviewer should not "fix" these English terms into coinages (for example
pānga, tāuru, tāputa, hātepe, kerēme, tauira whakahē, māka, piro, matapihi,
ripa, tahua, hukihuki). Please fix grammar, naturalness and macrons instead.

## Still unsure (phrasing)

- `problems.probe.invalidType.*`: "Me noho hei ..." for "Must be ...".
- `problems.submission.minLength`, `codeTooShort`: "Kia {count} pūāhua neke atu ..." (`codeTooShort` has 10).
- `problems.probe.exhaustedRefill` / `exhaustedRefillOne`: "Me submit kia {count} atu anō ngā wā ...".
- `feedback.segmentModal.relationalFeedback` / `multiStructuralFeedback`: number
  placement in "ō segment e {count}".
- Borrowed English verbs with te reo particles: "Submit i te Otinga",
  "E submit ana", "Debug i te test case".
- `feedback.correctness.status.ambiguousDesc` and `correctnessModal.summary*`:
  "pānui" (read) used for "interpret".
- Words kept in te reo that a reviewer may prefer in English or vice versa:
  "ngana" (attempt), "putanga" (version), "pāhekoheko" (interaction),
  "tau tōpū" (whole number), "kī" / "uara" (dict keys / values),
  "Code Tohutoro" (`feedback.segmentMapping.referenceCode`).
