/**
 * E2E Tests: Probeable Code and Probeable Spec in Java and C (issue #278)
 *
 * Seeded problem set e2e-languages (seed_e2e_data._seed_compiled_languages):
 *   p=5  e2e-java-probeable-code-1  repeatWord(String word, int times)
 *   p=6  e2e-c-probeable-code-1     countAbove(const int* nums, int nums_len, int limit)
 *   p=7  e2e-java-probeable-spec-1  isMultiple(int n, int of)
 *   p=8  e2e-c-probeable-spec-1     largestOf(const int* nums, int nums_len)
 * The Python flows of both types are in probeable-probing.spec.ts,
 * submission-probeable.spec.ts and probeable-spec.spec.ts.
 *
 * Probes compile and run the reference solution in the real sandbox image
 * inside the request; submissions are graded there too (CELERY_EAGER=true).
 * The mock LLM (USE_MOCK_OPENAI=true) answers an explanation with the
 * reference solution. The server must list java and c in
 * ENABLED_PROGRAMMING_LANGUAGES.
 *
 * Every test runs as a fresh student: probe history lives in Redis per
 * (problem, user) and submissions accumulate.
 */

import { test, expect, Page } from '@playwright/test';
import { grantAiConsent, navigateAsFreshStudent } from '../helpers/users';
import { getAceEditorValue, setAceEditorValue } from '../helpers/ace-editor';
import { submitCodeAndWait } from '../helpers/submission';
import { expectArgError, fillProbeArgs } from '../helpers/probe';
import { codeFeedback, probe, problemSet } from '../helpers/selectors';

const SET = '/courses/CS101-2024/problem-set/e2e-languages';
// The first probe of a reference solution waits for the compiler.
const PROBE_TIMEOUT = 20_000;
const GRADE_TIMEOUT = 90_000;

const JAVA_REPEAT = `public static String repeatWord(String word, int times) {
    String out = "";
    for (int i = 0; i < times; i++) {
        out += word;
    }
    return out;
}`;

const C_COUNT = `int countAbove(const int* nums, int nums_len, int limit) {
    int count = 0;
    for (int i = 0; i < nums_len; i++) {
        if (nums[i] > limit) count++;
    }
    return count;
}`;

async function open(page: Page, label: string, index: number) {
  const user = await navigateAsFreshStudent(page, label, `${SET}?p=${index}`);
  await expect(page.locator(probe.panel)).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(probe.badge)).toHaveText('· ∞');
  return user;
}

/** Probe with `args` and return the JSON input the page sent. */
async function probeWith(page: Page, args: string, shown: string): Promise<unknown> {
  await fillProbeArgs(page, args);
  const button = page.locator(probe.button);
  await expect(button).toBeEnabled();
  const responsePromise = page.waitForResponse(
    (resp) => resp.request().method() === 'POST' && /\/probe\/$/.test(new URL(resp.url()).pathname),
    { timeout: PROBE_TIMEOUT },
  );
  await button.click();
  const response = await responsePromise;
  const body = await response.json();
  expect(response.status(), JSON.stringify(body)).toBe(200);
  expect(body.success, JSON.stringify(body)).toBe(true);
  await expect(page.locator(probe.result)).toHaveText(shown);
  return response.request().postDataJSON().input;
}

async function explain(page: Page, text: string) {
  await setAceEditorValue(page, problemSet.promptEditor, text);
  const submit = page.locator(problemSet.submitButton);
  await expect(submit).toBeEnabled();
  await submit.click();
  await expect(page.locator(codeFeedback.ladder)).toBeVisible({ timeout: GRADE_TIMEOUT });
}

async function expectAllPass(page: Page, calls: string[], results: string[]) {
  await expect(page.locator(codeFeedback.pipPass)).toHaveCount(calls.length);
  await expect(page.locator(codeFeedback.pip)).toHaveCount(calls.length);
  const rows = page.locator(codeFeedback.passingItem);
  await expect(rows.locator('.test-call')).toHaveText(calls);
  await expect(rows.locator('.result')).toHaveText(results);
  await expect(
    page.locator(`${codeFeedback.attemptTrigger} .attempt-score-badge`),
  ).toHaveText('✓ 100%');
}

test.describe('Probeable Code in Java', () => {
  test.setTimeout(120_000);

  test('probe with Java values, then submit a correct method', async ({ page }) => {
    await open(page, 'java-pc', 5);

    // The editor starts with the method's header: Java needs the types.
    expect(await getAceEditorValue(page, '#codeEditor')).toContain(
      'public static String repeatWord(String word, int times)',
    );

    expect(await probeWith(page, '"ab", 3', '"ababab"')).toEqual({ word: 'ab', times: 3 });
    expect(await probeWith(page, '"say \\"hi\\"", 1', '"say \\"hi\\""')).toEqual({
      word: 'say "hi"',
      times: 1,
    });

    await page.locator(probe.historyButton).click();
    const rows = page.locator(probe.historyRow);
    await expect(rows.locator('.modal-call')).toHaveText([
      'repeatWord("say \\"hi\\"", 1)',
      'repeatWord("ab", 3)',
    ]);
    await page.locator(probe.close).click();

    await submitCodeAndWait(page, JAVA_REPEAT, GRADE_TIMEOUT);
    await expectAllPass(
      page,
      ['repeatWord("ab", 2)', 'repeatWord("x", 0)', 'repeatWord("x", -1)'],
      ['"abab"', '""', '""'],
    );
  });

  test('a wrong method stops at its first failing test', async ({ page }) => {
    await open(page, 'java-pc-wrong', 5);
    await submitCodeAndWait(page, JAVA_REPEAT.replace('i < times', 'i <= times'), GRADE_TIMEOUT);

    await expect(page.locator(codeFeedback.pipFail)).toHaveCount(1);
    const failing = page.locator(codeFeedback.failingItem);
    await expect(failing.locator('.test-call')).toHaveText('repeatWord("ab", 2)');
    await expect(failing.locator('.expected')).toHaveText('"abab"');
    await expect(failing.locator('.actual')).toHaveText('"ababab"');
    await expect(page.locator(codeFeedback.pipLock)).toHaveCount(2);
  });

  test('a value Java cannot hold is refused before it is sent', async ({ page }) => {
    await open(page, 'java-pc-range', 5);
    await fillProbeArgs(page, '"ab", 2147483648');
    await expectArgError(page, 'times', /2147483647/);
    await expect(page.locator(probe.button)).toBeDisabled();
    // Python's spelling of a string is not Java's.
    await fillProbeArgs(page, "'ab', 2");
    await expectArgError(page, 'word', /Use double quotes for a Java string, e\.g\. "abc"/);
    await expect(page.locator(probe.button)).toBeDisabled();
  });
});

test.describe('Probeable Code in C', () => {
  test.setTimeout(120_000);

  test('probe with an array, then submit a correct function', async ({ page }) => {
    await open(page, 'c-pc', 6);
    expect(await getAceEditorValue(page, '#codeEditor')).toContain(
      'int countAbove(const int* nums, int nums_len, int limit)',
    );

    // One argument for the array: its length is not the student's to pass.
    expect(await probeWith(page, '{1, 5, 9}, 4', '2')).toEqual({ nums: [1, 5, 9], limit: 4 });
    expect(await probeWith(page, '{}, 4', '0')).toEqual({ nums: [], limit: 4 });

    await submitCodeAndWait(page, C_COUNT, GRADE_TIMEOUT);
    await expectAllPass(
      page,
      ['countAbove({1, 5, 9}, 4)', 'countAbove({4, 4}, 4)', 'countAbove({}, 0)'],
      ['2', '0', '0'],
    );
  });

  test('a compile error shows the compiler message', async ({ page }) => {
    await open(page, 'c-pc-compile', 6);
    await submitCodeAndWait(page, C_COUNT.replace('return count;', 'return count'), GRADE_TIMEOUT);
    const error = page.locator(codeFeedback.failingItem).locator('.actual.is-error');
    await expect(error).toContainText(/error: expected .;. before/);
  });
});

test.describe('Probeable Spec in Java and C (mock LLM)', () => {
  test.setTimeout(120_000);

  test('Java: probe, then explain', async ({ page }) => {
    const user = await open(page, 'java-ps', 7);
    await grantAiConsent(page, user);

    expect(await probeWith(page, '6, 3', 'true')).toEqual({ n: 6, of: 3 });
    expect(await probeWith(page, 'n=7, of=3', 'false')).toEqual({ n: 7, of: 3 });

    await explain(page, 'Tells whether the first number is a multiple of the second one.');
    await expectAllPass(
      page,
      ['isMultiple(6, 3)', 'isMultiple(7, 3)', 'isMultiple(7, 0)'],
      ['true', 'false', 'false'],
    );
  });

  test('C: probe, then explain', async ({ page }) => {
    const user = await open(page, 'c-ps', 8);
    await grantAiConsent(page, user);

    expect(await probeWith(page, '{3, 8, 5}', '8')).toEqual({ nums: [3, 8, 5] });

    await explain(page, 'Returns the largest number in the array, or zero when it is empty.');
    await expectAllPass(
      page,
      ['largestOf({3, 8, 5})', 'largestOf({-2, -7})', 'largestOf({})'],
      ['8', '-2', '0'],
    );
  });
});
