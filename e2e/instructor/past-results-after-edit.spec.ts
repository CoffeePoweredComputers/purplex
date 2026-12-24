/**
 * E2E Tests -- a student's results after the author edits the problem
 *
 * A save in the editor used to delete the test results of every earlier
 * submission (#327). They must stay, with the values they were run with, when
 * the author edits a test and deletes others; a deleted hidden test's result
 * must stay hidden.
 *
 * A problem with submissions cannot be deleted, so the author is the admin: the
 * problem left behind does not show up in the instructor's list.
 *
 * Run: npx playwright test e2e/instructor/past-results-after-edit.spec.ts
 */

import { test, expect, Page } from '@playwright/test';
import { apiAs } from '../helpers/api';
import { cleanupCourse, uniqueTitle } from '../helpers/instructor';
import { navigateAs } from '../helpers/navigation';
import { codeFeedback } from '../helpers/selectors';
import { submitDebugFixAndWait } from '../helpers/submission';
import { enrollUser, freshStudent, injectUser } from '../helpers/users';

// The hidden test. Long, because the page also shows titles and ids that hold
// a timestamp.
const HIDDEN_INPUT = 1987654321;
const HIDDEN_EXPECTED = 2 * HIDDEN_INPUT;

const plain = { description: '', is_hidden: false, is_sample: false };

async function create(page: Page, role: 'admin' | 'instructor', path: string, body: object) {
  const { status, data } = await apiAs(page, role, 'POST', path, body);
  expect(status, JSON.stringify(data)).toBe(201);
  return data;
}

/** The student's one attempt: two visible tests failed, and the hidden one. */
async function expectOriginalResults(page: Page) {
  const failing = page.locator(codeFeedback.failingTest);
  await expect(failing).toHaveCount(2, { timeout: 15000 });
  await expect(failing.nth(0).locator('.test-call')).toHaveText('double(1)');
  await expect(failing.nth(0).locator('.expected')).toHaveText('2');
  await expect(failing.nth(0).locator('.actual')).toHaveText('1');
  await expect(failing.nth(1).locator('.test-call')).toHaveText('double(3)');
  await expect(failing.nth(1).locator('.expected')).toHaveText('6');
  await expect(page.locator(codeFeedback.hiddenLine)).toHaveText('0 of 1 hidden test passed');
  await expect(page.locator('body')).not.toContainText(String(HIDDEN_INPUT));
  await expect(page.locator('body')).not.toContainText(String(HIDDEN_EXPECTED));
}

test('earlier results survive an edited and two deleted tests', async ({ page }) => {
  test.setTimeout(120_000);
  const courseId = `E2E-327-${Date.now()}`;
  await navigateAs(page, 'instructor', '/instructor/problems');
  const problemSet = await create(page, 'instructor', '/api/instructor/problem-sets/', {
    title: uniqueTitle('Past results set'),
    is_public: true,
  });
  const problem = await create(page, 'admin', '/api/admin/problems/', {
    problem_sets: [problemSet.slug],
    problem_type: 'debug_fix',
    title: uniqueTitle('Past results'),
    function_name: 'double',
    function_signature: 'def double(x: int) -> int',
    reference_solution: 'def double(x):\n    return x * 2',
    buggy_code: 'def double(x):\n    return x + 2',
    test_cases: [
      { ...plain, inputs: [1], expected_output: 2, order: 0 },
      { ...plain, inputs: [3], expected_output: 6, order: 1 },
      { ...plain, inputs: [HIDDEN_INPUT], expected_output: HIDDEN_EXPECTED, is_hidden: true, order: 2 },
    ],
  });
  await create(page, 'instructor', '/api/instructor/courses/create/', {
    course_id: courseId,
    name: 'Past results',
    is_active: true,
    enrollment_open: true,
  });

  try {
    await create(page, 'instructor', `/api/instructor/courses/${courseId}/problem-sets/manage/`, {
      problem_set_slug: problemSet.slug,
    });
    const workPage = `/courses/${courseId}/problem-set/${problemSet.slug}?p=0`;
    const student = freshStudent('past-results');
    await injectUser(page, student);
    await enrollUser(page, student, courseId);
    await page.goto(workPage, { waitUntil: 'networkidle' });
    await submitDebugFixAndWait(page, 'def double(x):\n    return x');
    await expectOriginalResults(page);

    // The author changes the first test and deletes the other two.
    await navigateAs(page, 'admin', `/admin/problems/${problem.slug}/edit`);
    const rows = page.locator('.test-case');
    await expect(rows).toHaveCount(3, { timeout: 15000 });
    await rows.nth(0).locator('.smart-parameters .param-input').fill('50');
    await rows.nth(0).locator('.output-field-container .param-input').fill('100');
    await rows.nth(2).locator('.remove-btn').click();
    await rows.nth(1).locator('.remove-btn').click();
    const saved = page.waitForResponse(
      (response) => response.request().method() === 'PUT'
        && response.url().endsWith(`/api/admin/problems/${problem.slug}/`),
    );
    await page.getByRole('button', { name: /save/i }).click();
    expect((await saved).status()).toBe(200);
    const stored = await apiAs(page, 'admin', 'GET', `/api/admin/problems/${problem.slug}/`);
    expect(stored.data.test_cases).toEqual([
      { ...plain, id: problem.test_cases[0].id, inputs: [50], expected_output: 100, order: 0 },
    ]);

    await injectUser(page, student);
    await page.goto(workPage, { waitUntil: 'networkidle' });
    await expectOriginalResults(page);
  } finally {
    await cleanupCourse(page, courseId);
  }
});
