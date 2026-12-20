# Mandarin Chinese, Simplified (zh): embed strings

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

Least sure (Chinese):

- `feedback.abstraction.*`: "抽象程度" for *abstraction*.
- `feedback.refute.*`, `problems.refute.*`: "论断" for *claim* (alternatives: 断言, 命题), "推翻" for *disprove*.
- `problems.probe.*`: "探测" for *probe*, "预言机" for *oracle*.
- `problems.hintButton.hintTypes.*`: "子目标高亮", "建议追踪", "变量淡化" (hint names).
- `feedback.abstraction.segments` and `feedback.segmentModal.*`: "片段" for *segment*; "{level}理解" word order.
- `problems.hintButton.toggleAriaLabel`, `problems.pytutor.sizeView`, `problems.pytutor.setSizeAriaLabel`, `problems.pytutor.switchTheme`: the inserted value is English or an English-derived label, so these read mixed.
