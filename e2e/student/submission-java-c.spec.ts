/**
 * E2E Tests: Java and C submissions (Debug & Fix, EiPL, Prompt)
 *
 * Seeded problem set e2e-languages (seed_e2e_data._seed_compiled_languages):
 *   p=0  e2e-java-debugfix-1  isSorted(int[] nums), buggy: >= instead of >
 *   p=1  e2e-java-eipl-1      sumPositives(int[] nums)
 *   p=2  e2e-java-prompt-1    maxOf(int a, int b), function table
 *   p=3  e2e-c-debugfix-1     sumArray(const int* nums, int nums_len), loop from 1
 *   p=4  e2e-c-eipl-1         countZeros(const int* nums, int nums_len)
 * plus e2e-code p=0 (Python e2e-debugfix-1) to show Python is unchanged.
 *
 * Code runs in the real sandbox image (CELERY_EAGER=true: the submit request
 * grades synchronously), and the LLM is the mock (USE_MOCK_OPENAI=true), which
 * returns the reference solution as every EiPL/Prompt variation. The server
 * must list java and c in ENABLED_PROGRAMMING_LANGUAGES.
 *
 * Every test runs as a fresh student, so earlier submissions never leak in.
 */

import { test, expect, Page } from '@playwright/test';
import { navigateAsFreshStudent, grantAiConsent } from '../helpers/users';
import { submitDebugFixAndWait } from '../helpers/submission';
import { codeFeedback } from '../helpers/selectors';

const SET = '/courses/CS101-2024/problem-set/e2e-languages';
// Compiling five Java variations runs well past the default expect timeout.
const GRADE_TIMEOUT = 90_000;

const JAVA_FIXED = `public static boolean isSorted(int[] nums) {
    for (int i = 0; i + 1 < nums.length; i++) {
        if (nums[i] > nums[i + 1]) {
            return false;
        }
    }
    return true;
}`;

const C_FIXED = `int sumArray(const int* nums, int nums_len) {
    int total = 0;
    for (int i = 0; i < nums_len; i++) {
        total += nums[i];
    }
    return total;
}`;

async function openCodeProblem(page: Page, label: string, index: number, name: string) {
  await navigateAsFreshStudent(page, label, `${SET}?p=${index}`);
  const editor = page.locator('#codeEditor .ace_content').first();
  await expect(editor).toContainText(name, { timeout: 15_000 });
}

/** The correctness card's 'n/m pass' (the first metric card; abstraction follows). */
function correctnessMetric(page: Page) {
  return page.locator('.feedback-container .metric-card').first().locator('.status-metric');
}

/** Type an explanation into the EiPL/Prompt editor and wait for the graded result. */
async function explainAndWait(page: Page, text: string) {
  const input = page.locator('#promptEditor .ace_text-input').first();
  await input.focus();
  await page.keyboard.press('Control+a');
  await page.keyboard.press('Backspace');
  await page.keyboard.type(text, { delay: 5 });

  const submit = page.locator('#submitButton');
  await expect(submit).toBeEnabled();
  await submit.click();
  await expect(correctnessMetric(page)).toBeVisible({ timeout: GRADE_TIMEOUT });
}

test.describe('Java Debug & Fix', () => {
  test.setTimeout(120_000);

  test('the buggy Java method is pre-loaded', async ({ page }) => {
    await openCodeProblem(page, 'java-df-load', 0, 'isSorted');
    const editor = page.locator('#codeEditor .ace_content').first();
    await expect(editor).toContainText('public static boolean isSorted(int[] nums)');
    await expect(editor).toContainText('>=');
  });

  test('a wrong answer shows the failing test with Java values', async ({ page }) => {
    await openCodeProblem(page, 'java-df-wrong', 0, 'isSorted');
    const buggy = JAVA_FIXED.replace('nums[i] > nums[i + 1]', 'nums[i] >= nums[i + 1]');
    await submitDebugFixAndWait(page, buggy, GRADE_TIMEOUT);

    await expect(page.locator(codeFeedback.failingCount)).toHaveText(/1 Failing/);
    const failing = page.locator(codeFeedback.failingTest);
    await expect(failing).toHaveCount(1);
    await expect(failing.locator('.test-call')).toHaveText('isSorted({1, 1, 2})');
    await expect(failing.locator('.expected')).toHaveText('true');
    await expect(failing.locator('.actual')).toHaveText('false');
    // Python Tutor cannot trace Java, so there is no debug button.
    await expect(page.locator(codeFeedback.debugButton)).toHaveCount(0);
  });

  test('a compile error shows the compiler message', async ({ page }) => {
    await openCodeProblem(page, 'java-df-compile', 0, 'isSorted');
    await submitDebugFixAndWait(page, JAVA_FIXED.replace('return true;', 'return true'), GRADE_TIMEOUT);

    const error = page.locator(codeFeedback.failingTest).first().locator('.actual.is-error');
    await expect(error).toBeVisible();
    await expect(error).toContainText("';' expected");
    await expect(error).not.toContainText('Traceback');
  });

  test('a correct fix passes every test', async ({ page }) => {
    await openCodeProblem(page, 'java-df-fixed', 0, 'isSorted');
    await submitDebugFixAndWait(page, JAVA_FIXED, GRADE_TIMEOUT);

    await expect(page.locator(codeFeedback.failingCount)).toHaveText(/0 Failing/);
    await expect(page.locator(codeFeedback.failingTest)).toHaveCount(0);
    await expect(page.locator(codeFeedback.scoreBadge)).toContainText('100%');
  });
});

test.describe('C Debug & Fix', () => {
  test.setTimeout(120_000);

  test('a wrong answer shows the failing tests with C values', async ({ page }) => {
    await openCodeProblem(page, 'c-df-wrong', 3, 'sumArray');
    const editor = page.locator('#codeEditor .ace_content').first();
    await expect(editor).toContainText('int i = 1;');

    await submitDebugFixAndWait(page, C_FIXED.replace('int i = 0;', 'int i = 1;'), GRADE_TIMEOUT);

    const failing = page.locator(codeFeedback.failingTest);
    await expect(failing).toHaveCount(2);
    await expect(failing.first().locator('.test-call')).toHaveText('sumArray({1, 2, 3})');
    await expect(failing.first().locator('.expected')).toHaveText('6');
    await expect(failing.first().locator('.actual')).toHaveText('5');
  });

  test('a compile error shows the compiler message', async ({ page }) => {
    await openCodeProblem(page, 'c-df-compile', 3, 'sumArray');
    await submitDebugFixAndWait(page, C_FIXED.replace('return total;', 'return total'), GRADE_TIMEOUT);

    const error = page.locator(codeFeedback.failingTest).first().locator('.actual.is-error');
    await expect(error).toBeVisible();
    // gcc quotes the token typographically: expected ‘;’ before ‘}’ token
    await expect(error).toContainText(/error: expected .;. before/);
    await expect(error).not.toContainText('Traceback');
  });

  test('a renamed function fails every test and says why', async ({ page }) => {
    await openCodeProblem(page, 'c-df-renamed', 3, 'sumArray');
    await submitDebugFixAndWait(page, C_FIXED.replace('sumArray', 'sumAll'), GRADE_TIMEOUT);

    // All three tests fail: the two visible ones with the reason (not
    // "0 Passing 0 Failing"), the hidden one as a count.
    const failing = page.locator(codeFeedback.failingTest);
    await expect(failing).toHaveCount(2);
    await expect(failing.locator('.actual.is-error')).toHaveText(
      Array(2).fill('Code does not define the function sumArray'),
    );
    await expect(page.locator(codeFeedback.hiddenLine)).toHaveText('0 of 1 hidden test passed');
  });

  test('a correct fix passes every test', async ({ page }) => {
    await openCodeProblem(page, 'c-df-fixed', 3, 'sumArray');
    await submitDebugFixAndWait(page, C_FIXED, GRADE_TIMEOUT);

    await expect(page.locator(codeFeedback.failingCount)).toHaveText(/0 Failing/);
    await expect(page.locator(codeFeedback.scoreBadge)).toContainText('100%');
  });
});

test.describe('Java and C explanations (mock LLM)', () => {
  test.setTimeout(150_000);

  for (const { label, index, name, signature } of [
    {
      label: 'java-eipl',
      index: 1,
      name: 'sumPositives',
      signature: 'public static int sumPositives(int[] nums)',
    },
    {
      label: 'c-eipl',
      index: 4,
      name: 'countZeros',
      signature: 'int countZeros(const int* nums, int nums_len)',
    },
  ]) {
    test(`${name}: every generated version passes`, async ({ page }) => {
      const user = await navigateAsFreshStudent(page, label, `${SET}?p=${index}`);
      await grantAiConsent(page, user);
      await page.reload({ waitUntil: 'networkidle' });

      // The reference code is shown in the problem's own language.
      await expect(page.locator('.ace_content').first()).toContainText(signature, {
        timeout: 15_000,
      });

      await explainAndWait(
        page,
        `The function ${name} goes through the numbers and returns a count or total`,
      );
      await expect(correctnessMetric(page)).toHaveText('5/5 pass');

      // The generated code is in the problem's language.
      await page.locator('.feedback-container .metric-card').first().click();
      const modal = page.locator('.correctness-modal');
      await expect(modal).toBeVisible();
      await expect(modal.locator('.ace_content').first()).toContainText(signature);
    });
  }

  test('Java prompt (function table): every generated version passes', async ({ page }) => {
    const user = await navigateAsFreshStudent(page, 'java-prompt', `${SET}?p=2`);
    await grantAiConsent(page, user);
    await page.reload({ waitUntil: 'networkidle' });

    await explainAndWait(page, 'Return the larger of the two numbers it is given');
    await expect(correctnessMetric(page)).toHaveText('5/5 pass');
  });
});

test.describe('Python Debug & Fix is unchanged', () => {
  test.setTimeout(120_000);

  test('a correct Python fix passes every test', async ({ page }) => {
    await navigateAsFreshStudent(page, 'python-df', '/courses/CS101-2024/problem-set/e2e-code?p=0');
    await expect(page.locator('#codeEditor .ace_content').first()).toContainText('sum_to_n', {
      timeout: 15_000,
    });

    await submitDebugFixAndWait(
      page,
      'def sum_to_n(n):\n    total = 0\n    for i in range(1, n + 1):\n        total += i\n    return total',
    );

    await expect(page.locator(codeFeedback.failingCount)).toHaveText(/0 Failing/);
    await expect(page.locator(codeFeedback.scoreBadge)).toContainText('100%');
  });

  test('a wrong Python fix shows Python values', async ({ page }) => {
    await navigateAsFreshStudent(page, 'python-df-wrong', '/courses/CS101-2024/problem-set/e2e-code?p=0');
    await expect(page.locator('#codeEditor .ace_content').first()).toContainText('sum_to_n', {
      timeout: 15_000,
    });

    await submitDebugFixAndWait(page, 'def sum_to_n(n):\n    return n');

    const failing = page.locator(codeFeedback.failingTest);
    await expect(failing.first().locator('.test-call')).toHaveText('sum_to_n(5)');
    await expect(failing.first().locator('.expected')).toHaveText('15');
    await expect(failing.first().locator('.actual')).toHaveText('5');
  });
});
