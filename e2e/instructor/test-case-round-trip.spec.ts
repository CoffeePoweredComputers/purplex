/**
 * E2E Tests -- opening a problem in the editor and saving it unchanged
 *
 * A test case's hidden and sample flags must come through a save (#322), also in
 * an editor without a control for them: a hidden test that loses its flag is
 * shown to students. The rows keep their ids, so past results keep their test (#327).
 * Values the browser cannot send back as they are, the order numbers and a final
 * newline stay as stored (#328).
 *
 * Run: npx playwright test e2e/instructor/test-case-round-trip.spec.ts
 */

import { test, expect, type Page } from '@playwright/test';
import { apiAs } from '../helpers/api';
import { authoring, openTab } from '../helpers/authoring';
import { uniqueTitle } from '../helpers/instructor';
import { navigateAs } from '../helpers/navigation';

const TESTS = [
  { inputs: [1, 'a'], expected_output: 'a', description: 'plain', is_hidden: false, is_sample: false },
  { inputs: [2, 'None'], expected_output: 'None', description: ' hidden ', is_hidden: true, is_sample: false },
  // Not what the types say: a number and None in a str
  { inputs: [3, 4], expected_output: 4, description: 'sample', is_hidden: false, is_sample: true },
  { inputs: [5, null], expected_output: '', description: '', is_hidden: false, is_sample: false },
];
const HINTS = [
  {
    type: 'variable_fade', is_enabled: true, min_attempts: 2,
    content: { mappings: [{ from: 's', to: 'the text' }] },
  },
  {
    // Written, but not offered yet
    type: 'subgoal_highlight', is_enabled: false, min_attempts: 3,
    content: { subgoals: [{ line_start: 2, line_end: 2, title: 'Return', explanation: 'Gives it back' }] },
  },
  {
    type: 'suggested_trace', is_enabled: true, min_attempts: 1,
    content: { suggested_call: "pick(1, 'a')" },
  },
];
const SOLUTION = 'def pick(x, s):\n    return s\n';

const PROBES = {
  probe_mode: 'cooldown',
  max_probes: 7,
  refill_seconds: 90,
  cooldown_attempts: 2,
  cooldown_refill: 3,
  probe_first_reminder: true,
  default_probe: { x: 1, s: 'a "b", \'c\'' },
};
/** What each type has beside the function and its tests. */
const OWN_FIELDS: Record<string, object> = {
  eipl: {},
  debug_fix: {
    buggy_code: 'def pick(x, s):\n    return x\n',
    bug_hints: [{ level: 2, text: 'Look at the return.' }, { level: 1, text: 'What is returned?' }],
  },
  probeable_code: PROBES,
  probeable_spec: {
    ...PROBES,
    segmentation_threshold: 3,
    segmentation_config: { enabled: true, examples: {
      relational: { prompt: 'Gives s back.', segments: ['gives s back'], code_lines: [[1, 2]] },
      multi_structural: { prompt: '', segments: [], code_lines: [] },
    } },
  },
  prompt: {
    display_mode: 'function_table',
    display_data: { schema_version: 1, calls: [
      { args: [1, 'a'], return_value: 'a' },
      // Not what the types say
      { args: [2, null], return_value: 4 },
    ] },
  },
};

for (const role of ['admin', 'instructor'] as const) {
  /** Open the problem in the editor, press Save, and return what is stored. */
  const saveUnchanged = async (page: Page, slug: string) => {
    const url = `/api/${role}/problems/${slug}/`;
    const before = await apiAs(page, role, 'GET', url);

    await page.goto(`/${role}/problems/${slug}/edit`);
    const saveButton = page.getByRole('button', { name: /save/i });
    await expect(saveButton).toBeEnabled({ timeout: 15000 });
    // Only visiting the tabs changes nothing either
    for (const tab of await page.locator('[data-testid^="authoring-tab-"]').all()) {
      await tab.click();
    }
    if (!['refute', 'mcq'].includes(before.data.problem_type)) {
      await openTab(page, 'tests');
      await expect(page.locator(authoring.testRow)).toHaveCount(before.data.test_cases.length);
    }
    await expect(page.locator(authoring.status)).toHaveText('No changes');
    const saved = page.waitForResponse(
      (response) => response.request().method() === 'PUT' && response.url().endsWith(url),
      { timeout: 15000 },
    );
    await saveButton.click();
    expect((await saved).status()).toBe(200);

    const after = await apiAs(page, role, 'GET', url);
    expect(after.data.version).toBe(before.data.version + 1);
    return after.data;
  };

  test(`${role}: saving a problem unchanged keeps its test cases`, async ({ page }) => {
    await navigateAs(page, role, `/${role}/problems`);
    const created = await apiAs(page, role, 'POST', `/api/${role}/problems/`, {
      problem_type: 'probeable_code',
      title: uniqueTitle(`Round trip ${role}`),
      description: 'Returns the text.',
      function_name: 'pick',
      function_signature: 'def pick(x: int, s: str) -> str',
      reference_solution: SOLUTION,
      test_cases: TESTS,
    });
    expect(created.status).toBe(201);

    try {
      const after = await saveUnchanged(page, created.data.slug);
      expect(after.test_cases).toEqual(
        TESTS.map((fields, order) => ({
          ...fields, order, id: created.data.test_cases[order].id,
        })),
      );
      expect(after.reference_solution).toBe(SOLUTION);
    } finally {
      await apiAs(page, role, 'DELETE', `/api/${role}/problems/${created.data.slug}/`);
    }
  });

  for (const problemType of Object.keys(OWN_FIELDS)) {
    test(`${role}: saving a ${problemType} problem unchanged changes nothing`, async ({ page }) => {
      await navigateAs(page, role, `/${role}/problems`);
      const created = await apiAs(page, role, 'POST', `/api/${role}/problems/`, {
        problem_type: problemType,
        title: uniqueTitle(`Round trip ${problemType} ${role}`),
        description: 'Returns the text.\n\nWith two paragraphs.',
        difficulty: 'advanced',
        tags: ['strings', 'a b'],
        function_name: 'pick',
        // Spacing of its own, which the signature form would not write
        function_signature: 'def pick( x:int,s : str )->str',
        reference_solution: SOLUTION,
        test_cases: TESTS,
        ...OWN_FIELDS[problemType],
      });
      expect(created.status, JSON.stringify(created.data)).toBe(201);
      const url = `/api/${role}/problems/${created.data.slug}/`;

      try {
        if (problemType === 'eipl') {
          const stored = await apiAs(page, role, 'PUT', `${url}hints/`, { hints: HINTS });
          expect(stored.status, JSON.stringify(stored.data)).toBe(200);
        }
        const hintsOf = async () => (await apiAs(page, role, 'GET', `${url}hints/`)).data;
        const before = (await apiAs(page, role, 'GET', url)).data;
        const hintsBefore = await hintsOf();
        const after = await saveUnchanged(page, created.data.slug);
        expect({ ...after, version: 0, updated_at: '' }).toEqual({ ...before, version: 0, updated_at: '' });
        expect(await hintsOf()).toEqual(hintsBefore);
      } finally {
        await apiAs(page, role, 'DELETE', url);
      }
    });
  }

  test(`${role}: saving a problem unchanged keeps the function that is graded`, async ({ page }) => {
    await navigateAs(page, role, `/${role}/problems`);
    const created = await apiAs(page, role, 'POST', `/api/${role}/problems/`, {
      problem_type: 'eipl',
      title: uniqueTitle(`Round trip helper ${role}`),
      function_name: 'main_fn',
      function_signature: 'def main_fn(x: int) -> int:',
      reference_solution: 'def helper(y):\n    return y + 1\n\ndef main_fn(x):\n    return helper(x) * 2\n',
      test_cases: [{ inputs: [1], expected_output: 4 }],
    });
    expect(created.status, JSON.stringify(created.data)).toBe(201);
    try {
      const after = await saveUnchanged(page, created.data.slug);
      expect(after.function_name).toBe('main_fn');
      // The tests run that function too
      await page.getByTestId('tests-run').click();
      await expect(page.getByTestId('test-0-result')).toHaveText('Pass', { timeout: 30000 });
    } finally {
      await apiAs(page, role, 'DELETE', `/api/${role}/problems/${created.data.slug}/`);
    }
  });

  test(`${role}: saving a Refute problem unchanged changes nothing`, async ({ page }) => {
    await navigateAs(page, role, `/${role}/problems`);
    const refute = {
      question_text: 'Find an input that disproves the claim.',
      claim_text: 'The result is always positive',
      // JSON has no 2.0: the browser would send the float back as 2
      expected_counterexample: { x: -1, scale: 0.5 },
      reference_solution: 'def f(x, scale):\n    return x\n',
    };
    const created = await apiAs(page, role, 'POST', `/api/${role}/problems/`, {
      ...refute,
      problem_type: 'refute',
      title: uniqueTitle(`Refute round trip ${role}`),
      claim_predicate: 'result > 0',
      function_signature: 'def f(x: int, scale:float) -> int',
    });
    expect(created.status).toBe(201);

    try {
      const before = (await apiAs(page, role, 'GET', `/api/${role}/problems/${created.data.slug}/`)).data;
      const after = await saveUnchanged(page, created.data.slug);
      expect({ ...after, version: 0, updated_at: '' }).toEqual({ ...before, version: 0, updated_at: '' });
      expect(after).toMatchObject(refute);
    } finally {
      await apiAs(page, role, 'DELETE', `/api/${role}/problems/${created.data.slug}/`);
    }
  });

  test(`${role}: saving an MCQ problem unchanged changes nothing`, async ({ page }) => {
    await navigateAs(page, role, `/${role}/problems`);
    const question = {
      question_text: ' Which are even?\n',
      options: [
        { id: 'a', text: '2 ', is_correct: true, explanation: 'Two is even.' },
        { id: 'b', text: '3', is_correct: false, explanation: 'Three is odd.' },
        { id: 'c', text: '4', is_correct: true },
      ],
      allow_multiple: true,
      shuffle_options: true,
    };
    const created = await apiAs(page, role, 'POST', `/api/${role}/problems/`, {
      ...question,
      problem_type: 'mcq',
      title: uniqueTitle(`MCQ round trip ${role}`),
      tags: ['numbers'],
    });
    expect(created.status, JSON.stringify(created.data)).toBe(201);
    const url = `/api/${role}/problems/${created.data.slug}/`;

    try {
      const before = (await apiAs(page, role, 'GET', url)).data;
      expect(before).toMatchObject({ options: question.options, allow_multiple: true, shuffle_options: true });
      const after = await saveUnchanged(page, created.data.slug);
      expect({ ...after, version: 0, updated_at: '' }).toEqual({ ...before, version: 0, updated_at: '' });
    } finally {
      await apiAs(page, role, 'DELETE', url);
    }
  });
}
