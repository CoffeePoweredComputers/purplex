/**
 * E2E Tests -- opening a problem in the editor and saving it unchanged
 *
 * The editor has no control for a test case's hidden and sample flags, and a
 * save replaces the stored test cases. The flags must come through (#322):
 * a hidden test that loses its flag is shown to students.
 *
 * Run: npx playwright test e2e/instructor/test-case-round-trip.spec.ts
 */

import { test, expect } from '@playwright/test';
import { apiAs } from '../helpers/api';
import { uniqueTitle } from '../helpers/instructor';
import { navigateAs } from '../helpers/navigation';

const TESTS = [
  { inputs: [1], expected_output: 2, description: 'plain', is_hidden: false, is_sample: false, order: 0 },
  { inputs: [2], expected_output: 4, description: 'hidden', is_hidden: true, is_sample: false, order: 1 },
  { inputs: [3], expected_output: 6, description: 'sample', is_hidden: false, is_sample: true, order: 2 },
];

/** The stored tests without the row ids, which change on every save. */
function withoutIds(testCases: Array<Record<string, unknown>>) {
  return testCases.map(({ id: _id, ...fields }) => fields);
}

for (const role of ['admin', 'instructor'] as const) {
  test(`${role}: saving a problem unchanged keeps its test cases`, async ({ page }) => {
    await navigateAs(page, role, `/${role}/problems`);
    const created = await apiAs(page, role, 'POST', `/api/${role}/problems/`, {
      problem_type: 'probeable_code',
      title: uniqueTitle(`Round trip ${role}`),
      description: 'Doubles a number.',
      function_name: 'double',
      function_signature: 'def double(x: int) -> int',
      reference_solution: 'def double(x):\n    return x * 2',
      test_cases: TESTS,
    });
    expect(created.status).toBe(201);
    const url = `/api/${role}/problems/${created.data.slug}/`;

    try {
      await page.goto(`/${role}/problems/${created.data.slug}/edit`);
      await expect(page.locator('.test-case')).toHaveCount(TESTS.length, { timeout: 15000 });

      const saved = page.waitForResponse(
        (response) => response.request().method() === 'PUT' && response.url().endsWith(url),
      );
      await page.getByRole('button', { name: /save/i }).click();
      expect((await saved).status()).toBe(200);

      const stored = await apiAs(page, role, 'GET', url);
      expect(stored.data.version).toBe(created.data.version + 1);
      expect(withoutIds(stored.data.test_cases)).toEqual(TESTS);
    } finally {
      await apiAs(page, role, 'DELETE', url);
    }
  });
}
