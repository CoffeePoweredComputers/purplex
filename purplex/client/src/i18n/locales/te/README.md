# Telugu (te): embed strings

Machine-drafted 2026-12-19, not yet reviewed by a native speaker.

This folder has only the strings the embed (`/embed/<public_id>/`) can show:
the set that `src/i18n/__tests__/embedLocales.test.ts` traces from
`src/embed-main.ts` (282 keys on 2026-12-19). Every other key falls back to
English (vue-i18n `fallbackLocale`). `admin.json` and `auth.json` are empty
on purpose; the files mirror `../es/` so the locale loads like any other.

Placeholders (`{count}`), the escaped braces in `problems.probe.invalidType.dict`
and code words (`true`, `false`, `dict`, `list`, `Python`, `Python Tutor`,
`ESC`, `Escape`, `URL`, `AI`) are kept as in English.

Please have a native speaker who knows programming review it before relying
on it; the strings the drafter was least sure of are listed below.

Least sure (Telugu):

- `feedback.abstraction.*`: "సంగ్రహణ" for *abstraction*.
- `problems.hintButton.hintTypes.*`: hint names "ఉప-లక్ష్య హైలైటింగ్", "సూచించిన ట్రేస్", "వేరియబుల్ ఫేడ్", "అంచు సందర్భం" (*edge case*).
- `problems.probe.*`: *probe* transliterated as "ప్రోబ్"; "ఒరాకిల్" for *oracle*.
- `feedback.refute.*`, `problems.refute.*`: "ప్రతి-ఉదాహరణ" (*counterexample*), "వాదన" (*claim*).
- `problems.probe.lineError.positionalAfterKeyword`: "స్థాన ఆర్గ్యుమెంట్" (*positional argument*).
- `problems.probeableSpec.sectionLabel`: "స్పెసిఫికేషన్" (*specification*).
- `problems.display.returnsHeader`: "తిరిగి ఇచ్చేది" (*Returns*).
- `feedback.correctness.label`: "సరైనత" (*correctness*).
- English loanwords (కోడ్, టెస్ట్, ఫంక్షన్, ఇన్‌పుట్, డీబగ్) are used throughout.
