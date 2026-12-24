# Purplex in PrairieLearn

`example-course/` is a minimal PrairieLearn course that shows Purplex
problems inside PrairieLearn questions and gives PrairieLearn credit for
them, using the course element `pl-purplex`:

- `elements/pl-purplex/`: the element. Copy this directory into your
  course's `elements/`.
- `serverFilesCourse/purplex/config.example.json`: copy to `config.json`
  with the Purplex address and the key Purplex's admin gave you, and commit
  it to your course repository, which must be private (PrairieLearn reads
  only what is in the repository). Do not copy this example's `.gitignore`.
- `questions/purplex-debug-fix/`, `questions/purplex-eipl/`: one question
  per problem type; replace the `embed` ids with your own.
  `questions/purplex-debug-fix-manual/` (`auto-grade="false"`) and
  `questions/purplex-debug-fix-full/` (`auto-grade-on="full"`) show the
  other auto-grade settings on the same embed;
  `questions/purplex-debug-fix-one-variant/` (`"singleVariant": true`) lets
  students keep submitting to the same variant.
- `courseInstances/Example/`: one homework with the five questions.

**Auto-grade is on by default**: as soon as Purplex reports a score the
question saves and grades itself, and PrairieLearn's Save and Save & Grade
buttons are hidden. **Each report is a graded submission, so on an
assessment with limited attempts it spends an attempt at once, whatever the
score.** Change it per question on the element:

| Attribute | Default | Meaning |
|---|---|---|
| `auto-grade` | `true` | `false`: the student presses Save & Grade. |
| `auto-grade-on` | `any` | `full`: only a full score is submitted by itself; a lower one brings the buttons back. |

It presses PrairieLearn's own Save & Grade button (verified against the
PrairieLearn image pinned in `e2e/prairielearn/prairielearn.sh`, digest
`sha256:cc44dfe475e9bf9d383d47ee0897711c4d1d41006de2354fbef11fc14fc09774`),
so it may need updating when PrairieLearn changes its question page; if it
cannot, the buttons come back with "Press Save & Grade to record your
score." A question with any other answer input, or two `pl-purplex`, is
never auto-graded. Details:
[Auto-grade](../../docs/integrations/PRAIRIELEARN.md#auto-grade).

Step-by-step install into your own course repository:
[Adding the element to your own course repository](../../docs/integrations/PRAIRIELEARN.md#adding-the-element-to-your-own-course-repository).
Setup for the Purplex admin, the threat model, what a
student sees and a checklist for a real course:
[docs/integrations/PRAIRIELEARN.md](../../docs/integrations/PRAIRIELEARN.md).

`elements/pl-purplex/purplex_pl_protocol.py` is a verbatim copy of
`purplex/embed/pl_protocol.py`; change the original and copy it again
(`tests/unit/test_pl_purplex_element.py` fails until both match).

Run the example course against a local Purplex in the official PrairieLearn
image: `e2e/prairielearn/prairielearn.sh start` (see `e2e/prairielearn/`).
