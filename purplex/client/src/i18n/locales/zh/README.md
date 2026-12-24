# Mandarin Chinese, Simplified (zh): embed strings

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

## Code-mixed by design

The strings are written the way a Chinese CS course would write them, not as
pure Chinese:

- Standard Chinese CS words stay Chinese: 代码, 函数, 输入, 输出, 测试,
  测试用例, 提交, 参数, 返回值, 调试, 反例, 抽象, 提示 (hint), 得分,
  客户 (the client students question in Probeable problems).
- Terms with no widely used Chinese equivalent stay in English, on purpose:
  probe, oracle, claim (Refute), prompt (EiPL/Prompt submission, kept apart
  from 提示 = hint), trace (Suggested Trace sense), bug, and the hint-type
  names Variable Fade, Subgoal Highlighting, Suggested Trace, Edge Case.
  Reviewers should not replace these with coinages (the first draft had
  探测, 预言机, 论断, 变量淡化, 子目标高亮, 建议追踪).
- Convention: one half-width space between Chinese and Latin words or
  numbers (使用 oracle, 第 {n} 次运行), none next to full-width punctuation.

## Still unsure (phrasing)

- `feedback.abstraction.segments`, `feedback.segmentModal.*`: 片段 for
  *segment* of an explanation (alternative: 段, or English segment).
- `feedback.segmentModal.levelDetailed`, `feedback.abstraction.status.tooDetailed`:
  偏重细节 / 过于细致.
- `problems.probeableSpec.sectionLabel`: 规格说明 for *specification* may read
  stiff (alternative: 函数说明, or spec).
- `problems.probe.rule.*`: 次 (times) used to count questions.
- `problems.pytutor.switchTheme`: the inserted theme name is English
  (切换到 light 背景).
- `problems.hintButton.hintTypes.structural`, `.implementation`: kept as
  结构 / 实现; no English name is used for these.
