/**
 * E2E Tests -- opening a problem in the editor and saving it unchanged
 *
 * The editor has no control for a test case's hidden and sample flags. They
 * must come through a save (#322): a hidden test that loses its flag is shown to
 * students. The rows keep their ids, so past results keep their test (#327).
 * Values the browser cannot send back as they are, the order numbers and a final
 * newline stay as stored (#328).
 *
 * Run: npx playwright test e2e/instructor/test-case-round-trip.spec.ts
 */

import { test, expect, type Page } from '@playwright/test';
import { apiAs } from '../helpers/api';
import { uniqueTitle } from '../helpers/instructor';
import { navigateAs } from '../helpers/navigation';

const TESTS = [
  { inputs: [1, 'a'], expected_output: 'a', description: 'plain', is_hidden: false, is_sample: false },
  { inputs: [2, 'None'], expected_output: 'None', description: ' hidden ', is_hidden: true, is_sample: false },
  // Not what the types say: a number and None in a str
  { inputs: [3, 4], expected_output: 4, description: 'sample', is_hidden: false, is_sample: true },
  { inputs: [5, null], expected_output: '', description: '', is_hidden: false, is_sample: false },
];
const SOLUTION = 'def pick(x, s):\n    return s\n';

for (const role of ['admin', 'instructor'] as const) {
  /** Open the problem in the editor, press Save, and return what is stored. */
  const saveUnchanged = async (page: Page, slug: string) => {
    const url = `/api/${role}/problems/${slug}/`;
    const before = await apiAs(page, role, 'GET', url);

    await page.goto(`/${role}/problems/${slug}/edit`);
    const saveButton = page.getByRole('button', { name: /save/i });
    await expect(saveButton).toBeEnabled({ timeout: 15000 });
    await expect(page.locator('.test-case')).toHaveCount(before.data.test_cases?.length ?? 0);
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

  test(`${role}: saving a Refute problem unchanged keeps its question and counterexample`, async ({ page }) => {
    await navigateAs(page, role, `/${role}/problems`);
    const refute = {
      question_text: 'Find an input that disproves the claim.',
      claim_text: 'The result is always positive',
      expected_counterexample: { x: -1 },
      reference_solution: 'def f(x):\n    return x\n',
    };
    const created = await apiAs(page, role, 'POST', `/api/${role}/problems/`, {
      ...refute,
      problem_type: 'refute',
      title: uniqueTitle(`Refute round trip ${role}`),
      claim_predicate: 'result > 0',
      function_signature: 'def f(x: int) -> int',
    });
    expect(created.status).toBe(201);

    try {
      const after = await saveUnchanged(page, created.data.slug);
      expect(after).toMatchObject(refute);
    } finally {
      await apiAs(page, role, 'DELETE', `/api/${role}/problems/${created.data.slug}/`);
    }
  });
}
