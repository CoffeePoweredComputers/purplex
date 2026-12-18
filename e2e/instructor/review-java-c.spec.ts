/**
 * E2E Tests: Reviewing a student's Java or C submission
 *
 * A fresh student submits C code that does not compile to the seeded
 * e2e-c-debugfix-1 (sumArray, problem set e2e-languages, p=3). The instructor
 * then opens it from the course submissions page, in the modal and on the
 * full page, and sees gcc's message and each test's call written in C, as the
 * student feedback writes it: sumArray({1, 2, 3}).
 *
 * Needs ENABLED_PROGRAMMING_LANGUAGES=python,java,c, CELERY_EAGER=true and the
 * sandbox image, like e2e/student/submission-java-c.spec.ts.
 */

import { test, expect } from '@playwright/test';
import { navigateAs } from '../helpers/navigation';
import { navigateAsFreshStudent } from '../helpers/users';
import { submitDebugFixAndWait } from '../helpers/submission';
import { codeFeedback } from '../helpers/selectors';

const PROBLEM = '/courses/CS101-2024/problem-set/e2e-languages?p=3';
const SUBMISSIONS_URL = '/instructor/courses/CS101-2024/submissions';
const GRADE_TIMEOUT = 90_000;

const C_COMPILE_ERROR = `int sumArray(const int* nums, int nums_len) {
    int total = 0;
    for (int i = 0; i < nums_len; i++) {
        total += nums[i];
    }
    return total
}`;

// gcc quotes the token typographically: expected ‘;’ before ‘}’ token
const GCC_MESSAGE = /error: expected .;. before/;

test.describe('Instructor review of a C submission', () => {
  test.setTimeout(150_000);

  test('a compile error shows the compiler message and C calls', async ({ page }) => {
    const student = await navigateAsFreshStudent(page, 'c-review-compile', PROBLEM);
    await expect(page.locator('#codeEditor .ace_content').first()).toContainText('sumArray', {
      timeout: 15_000,
    });
    await submitDebugFixAndWait(page, C_COMPILE_ERROR, GRADE_TIMEOUT);
    await expect(
      page.locator(codeFeedback.failingTest).first().locator('.actual.is-error'),
    ).toContainText(GCC_MESSAGE);

    await navigateAs(page, 'instructor', SUBMISSIONS_URL);
    await page.locator('#search').fill(student.email.split('@')[0]);
    const view = page.locator('.data-table tbody tr .view-button');
    await expect(view).toHaveCount(1, { timeout: 15_000 });
    await view.click();

    const modal = page.getByRole('dialog', { name: 'Submission Details' });
    await expect(modal).toBeVisible();
    const failing = modal.locator('.test-item.failing');
    await expect(failing.first().locator('.test-call')).toHaveText('sumArray({1, 2, 3})', {
      timeout: 15_000,
    });
    await expect(failing.first().locator('.actual.is-error')).toContainText(GCC_MESSAGE);
    await expect(modal.locator('.test-call', { hasText: 'sumArray({5})' })).toHaveCount(1);
    await expect(modal.locator('.test-call', { hasText: '[[' })).toHaveCount(0);

    await modal.locator('.expand-btn').click();
    await expect(page).toHaveURL(/\/instructor\/courses\/CS101-2024\/submissions\/[^/]+$/);
    const calls = page.locator('.test-item .test-call');
    await expect(calls.first()).toHaveText('sumArray({1, 2, 3})', { timeout: 15_000 });
    await expect(page.locator('.test-item .test-actual.is-error').first()).toContainText(
      GCC_MESSAGE,
    );
    await expect(page.locator('.test-item .test-call', { hasText: '[[' })).toHaveCount(0);
  });
});
