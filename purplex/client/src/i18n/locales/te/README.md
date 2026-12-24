# Telugu (te): embed strings

Machine draft (2026-12-19), not reviewed by a native speaker.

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
`ESC`, `Escape`, `URL`, `AI`) are kept as in English.

## Style: code-mixed on purpose

The strings are written the way Telugu-speaking computing classes talk:
Telugu sentences (grammar, case endings, verbs, everyday words) with the
technical and platform terms left in English, in Latin script. For example
"మీ solution ని submit చేయండి", "Test {n} fail అయింది".

This is deliberate. Do not "fix" the English terms into Telugu coinages
(e.g. సంగ్రహణ for *abstraction*, ప్రతి-ఉదాహరణ for *counterexample*) or into
Telugu-script transliterations (కోడ్, టెస్ట్, ఫంక్షన్). Hint-type names
(Variable Fade, Subgoal Highlighting, Suggested Trace, Edge Case) and
problem-type names (EiPL, Debug-fix, Prompt, Probeable, Refute) stay in
English.

A reviewer should check that each sentence sounds natural, not that every
word is Telugu.

## Still unsure (phrasing)

- `feedback.segmentModal.levelUnderstanding` with `levelExcellent` /
  `levelDetailed` / `levelUnknown`: "{level} అవగాహన" with adjectival
  "అద్భుతమైన" / "వివరణాత్మక" / "తెలియని" may read stiffly.
- `feedback.tests.expected` vs `got`: "Expected:" kept in English next to
  Telugu "వచ్చింది:"; a class might prefer both in English or both in Telugu.
- `feedback.correctness.status.ambiguous*`, `correctnessModal.summaryHeadlinePartial`:
  "అస్పష్టంగా" for *ambiguous*; some classes may just say "ambiguous".
- `problems.refute.claimHolds`: "claim నిలుస్తుంది" for *claim holds*.
- `problems.probe.invalidType.float`: "సంఖ్య" (number) next to "Integer" in
  `int` / `intRange`.
- `feedback.sse.connectionLost`: long, may want a shorter wording.
