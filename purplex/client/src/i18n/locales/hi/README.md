# Hindi (hi): embed strings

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

Least sure (Hindi):

- `feedback.abstraction.*`, `feedback.nextStep.reviewAbstraction`: "अमूर्तता" for *abstraction*.
- `problems.hintButton.hintTypes.*`: hint names "उप-लक्ष्य हाइलाइटिंग", "सुझाया गया ट्रेस", "वेरिएबल फ़ेड", "सीमांत स्थिति" (*edge case*).
- `problems.probe.*`: *probe* transliterated as "प्रोब"; "ओरेकल" for *oracle*.
- `feedback.refute.*`, `problems.refute.*`: "प्रति-उदाहरण" (*counterexample*), "दावा" (*claim*), "गलत साबित करें" (*disprove*).
- `problems.probe.lineError.positionalAfterKeyword`: "स्थितिगत आर्ग्युमेंट" (*positional argument*).
- `problems.probeableSpec.sectionLabel`: "विनिर्देश" (*specification*).
- `problems.display.returnsHeader`: "लौटाता है" (*Returns*, a table header).
- English loanwords (कोड, टेस्ट, फ़ंक्शन, इनपुट, सबमिट, डीबग) are used throughout, as is common in Indian CS teaching; a reviewer may prefer more Hindi terms.
