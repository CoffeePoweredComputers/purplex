# Hindi (hi): embed strings

Machine draft (2026-12-19), **not reviewed by a native speaker**.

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
`ESC`, `Escape`, `URL`, `AI`) are kept as in English. No string may contain a
bare `@` (vue-i18n linked-message syntax).

## Style: code-mixed on purpose

The strings are deliberately written in code-mixed Hindi, the way Indian CS
classes speak: Hindi grammar, verbs and everyday words in Devanagari, with
technical and platform terms kept in English, in Latin script ("अपना solution
submit करें", "{count} fail", "Function का output"). This includes function,
input, output, code, test, test case, debug, argument, positional argument,
client, question, probe, oracle, counterexample, claim, abstraction, specification, segment,
score, feedback, dialog, hint, and the hint-type and problem-type names
(Variable Fade, Subgoal Highlighting, Suggested Trace, Edge Case, EiPL,
Debug-fix, Probeable, Refute).

A reviewer should **not** "fix" these into Hindi coinages (अमूर्तता,
विनिर्देश, प्रति-उदाहरण, ...) or Devanagari transliterations (कोड, टेस्ट,
फ़ंक्शन, ...). That is the owner's instruction, not an oversight. Review the
Hindi phrasing around them instead.

"लोड हो रहा है" stays in Devanagari because it reads as ordinary Hindi UI
text. Test results use Latin "pass"/"fail" throughout, to match "test".

## Still unsure (phrasing)

- `feedback.yourExplanation`, `feedback.banner.*`, `feedback.correctnessModal.summary*`: "व्याख्या" for *explanation*; "आपका explanation" may sound more natural to students.
- `feedback.correctness.status.ambiguous`, `feedback.correctnessModal.summaryHeadlinePartial`: "अस्पष्ट" means *unclear* more than *ambiguous*; `summaryHeadlineAll` paraphrases *unambiguous* as "इसका एक ही मतलब निकलता है".
- `feedback.abstraction.segmentThreshold`: "(target {threshold})" for *(want {threshold})*.
- `feedback.segmentModal.title`, `levelUnderstanding`: "समझ के स्तर का analysis", "{level} समझ" with level "उत्कृष्ट"/"विस्तृत".
- `problems.refute.claimHolds`: lowercase "claim सही है", which follows another element in the English UI.
- `problems.probe.invalidType.int`, `intRange`: "पूर्ण संख्या" (school-maths Hindi) for *whole number*; "integer" is an option.
