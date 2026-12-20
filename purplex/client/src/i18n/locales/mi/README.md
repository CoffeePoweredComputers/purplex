# Te Reo Māori (mi): embed strings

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

The product name in Te Reo Māori is **Panga Poroporo** (`src/i18n/brand.ts`),
the one native-translated item; no embed string names the product today. The
old `locales/mi` files on `release/v1.0.0` (brand name "Pāpuraruraru") are
of unknown origin and were used only as a starting point for a few strings.

Kept in English where no established term was known to the drafter:
*abstraction* (`feedback.abstraction.label` stays "ABSTRACTION"), *Edge Case*,
*Subgoal Highlighting*, *Suggested Trace*, *Variable Fade*, *probe*, *debug* /
*debugger*, *trace*, *argument*, *oracle*, *terminal*, *specification*.

Least sure (Te Reo Māori):

- "pānga" (*function*), "tāuru" (*input*), "tāputa" (*output*), "hātepe" (*algorithm*).
- "kerēme" (*claim*), "tauira whakahē" (*counterexample*), "whakahē" (*disprove*).
- "māka" / "mākahia" (*grading*), "piro" (*score*), "ngana" (*attempt*).
- "Tohutohu" (*hints*), "tahua" (*menu*), "matapihi" (*dialog/modal*), "ripa" (*browser tab*), "paewhiri whakahaere" (*admin panel*), "hukihuki" (*draft*).
- "whakaaturanga" (*demo*), "rapanga" (*problem*), "whakamāori" (*interpret*), "argument tūnga" (*positional argument*).
- Sentences mixing English words into Māori grammar (e.g. "Kua probe kē") need a speaker's judgement.
