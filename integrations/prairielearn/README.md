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
- `courseInstances/Example/`: one homework with both questions.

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
