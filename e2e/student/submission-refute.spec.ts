/**
 * E2E Tests: Refute, try inputs and submit a counterexample
 *
 * Seeded problem set e2e-languages (seed_e2e_data._seed_compiled_languages):
 *   p=9   e2e-java-refute-1    doubled(int n), claim: result > n
 *   p=10  e2e-c-refute-1       lastOf(const int* nums, int nums_len),
 *                              claim: the result is the largest number
 *   p=11  e2e-python-refute-1  halve(n), claim: result < n
 * (e2e-refute-1 is in a set that is closed, see submission-probeable.spec.ts.)
 *
 * Every try calls the function in the sandbox image inside the request, and
 * so does the submission. Every test runs as a fresh student.
 */

import { test, expect, Page } from '@playwright/test';
import { apiAsUser, navigateAsFreshStudent } from '../helpers/users';

const SET = '/courses/CS101-2024/problem-set/e2e-languages';
const RUN_TIMEOUT = 20_000;

const row = '.refute-input .attempt-row';
const submitButton = '.refute-input .submit-button';

async function open(page: Page, label: string, index: number, claim: string) {
  const user = await navigateAsFreshStudent(page, label, `${SET}?p=${index}`);
  await expect(page.locator('.refute-input .claim-text')).toHaveText(`"${claim}"`, {
    timeout: 15_000,
  });
  return user;
}

/** The results panel shows this attempt, not the "enter arguments and submit" text. */
async function expectOutcome(
  page: Page,
  { verdict, input, output }: { verdict: string; input: string | RegExp; output: string },
) {
  const panel = page.locator('.refute-feedback');
  await expect(panel.locator('.result-label')).toHaveText(verdict, { timeout: 15_000 });
  await expect(panel.locator('.input-display')).toHaveText(input);
  await expect(panel.locator('.output-display code')).toHaveText(output);
  await expect(panel.locator('.no-result')).toHaveCount(0);
}

/** Fill one parameter, press Test, and return the JSON input the page sent. */
async function tryInput(page: Page, name: string, text: string): Promise<unknown> {
  await page.locator(`#param-${name}`).fill(text);
  const button = page.locator('.refute-input .test-btn');
  await expect(button).toBeEnabled();
  const responsePromise = page.waitForResponse((r) => r.url().endsWith('/test-counterexample/'), {
    timeout: RUN_TIMEOUT,
  });
  await button.click();
  const response = await responsePromise;
  const body = await response.json();
  expect(response.status(), JSON.stringify(body)).toBe(200);
  expect(body.success, JSON.stringify(body)).toBe(true);
  return response.request().postDataJSON().input;
}

for (const { language, index, claim, name, holds, refutes, wrong } of [
  {
    language: 'Java',
    index: 9,
    claim: 'doubled always returns a larger number',
    name: 'n',
    holds: { text: '4', sent: { n: 4 }, call: 'doubled(4)', result: '8', shown: 'doubled(4)' },
    refutes: { text: '-3', sent: { n: -3 }, call: 'doubled(-3)', result: '-6', shown: 'doubled(-3)' },
    wrong: '2147483648',
  },
  {
    language: 'C',
    index: 10,
    claim: 'lastOf always returns the largest number',
    name: 'nums',
    holds: { text: '{1, 2}', sent: { nums: [1, 2] }, call: 'lastOf({1, 2})', result: '2', shown: 'lastOf({1, 2})' },
    refutes: { text: '{5, 2}', sent: { nums: [5, 2] }, call: 'lastOf({5, 2})', result: '2', shown: 'lastOf({5, 2})' },
    wrong: '{1, true}',
  },
  {
    language: 'Python',
    index: 11,
    claim: 'halve always returns a smaller number',
    name: 'n',
    holds: { text: '10', sent: { n: 10 }, call: 'halve(n=10)', result: '5', shown: /"n": 10/ },
    refutes: { text: '0', sent: { n: 0 }, call: 'halve(n=0)', result: '0', shown: /"n": 0/ },
    wrong: 'abc',
  },
]) {
  test(`${language}: an input that keeps the claim, then a counterexample, then submit`, async ({
    page,
  }) => {
    test.setTimeout(90_000);
    const user = await open(page, `refute-${language.toLowerCase()}`, index, claim);

    // A value of the wrong type is explained and cannot be tried.
    await page.locator(`#param-${name}`).fill(wrong);
    await expect(page.locator(`#param-error-${name}`)).toBeVisible();
    await expect(page.locator('.refute-input .test-btn')).toBeDisabled();

    expect(await tryInput(page, name, holds.text)).toEqual(holds.sent);
    await expect(page.locator(row)).toHaveCount(1);
    await expect(page.locator(`${row} .attempt-call`)).toHaveText(holds.call);
    await expect(page.locator(`${row} .attempt-result`)).toHaveText(holds.result);
    await expect(page.locator(`${row} .badge-muted`)).toHaveText('claim holds');
    await expect(page.locator(submitButton)).toHaveCount(0);

    expect(await tryInput(page, name, refutes.text)).toEqual(refutes.sent);
    await expect(page.locator(row)).toHaveCount(2);
    const latest = page.locator(row).first();
    await expect(latest.locator('.attempt-call')).toHaveText(refutes.call);
    await expect(latest.locator('.attempt-result')).toHaveText(refutes.result);
    await expect(latest.locator('.badge-success')).toHaveText('✓ DISPROVES');

    await expect(page.locator(submitButton)).toContainText(
      `Submit ${refutes.call} as counterexample`,
    );
    const responsePromise = page.waitForResponse((r) => r.url().endsWith('/api/submit/'), {
      timeout: RUN_TIMEOUT,
    });
    await page.locator(submitButton).click();
    const response = await responsePromise;
    const body = await response.json();
    expect(response.status(), JSON.stringify(body)).toBe(200);
    expect(body.claim_disproven).toBe(true);
    expect(body.score).toBe(100);
    await expect(page.locator('.notification-container .notification.success')).toContainText(
      `Problem ${index + 1}: Correct!`,
    );

    // The panel shows the counterexample at once, after visiting another
    // problem, and after a reload.
    const found = {
      verdict: 'Counterexample Found!',
      input: refutes.shown,
      output: refutes.result,
    };
    await expectOutcome(page, found);
    const problems = page.locator('.problem-progress .progress-bar');
    for (const visited of [index - 1, index]) {
      await problems.nth(visited).click();
      await expect(problems.nth(visited)).toHaveClass(/active/);
    }
    await expectOutcome(page, found);
    await page.reload({ waitUntil: 'networkidle' });
    await expectOutcome(page, found);

    // The same input graded through the API as one that keeps the claim.
    const { status, data } = await apiAsUser(page, user, 'POST', '/api/submit/', {
      problem_slug: body.problem_slug,
      problem_set_slug: 'e2e-languages',
      course_id: 'CS101-2024',
      raw_input: JSON.stringify(holds.sent),
    });
    expect(status).toBe(200);
    expect(data.claim_disproven).toBe(false);
    expect(data.score).toBe(0);
    await page.reload({ waitUntil: 'networkidle' });
    await expectOutcome(page, {
      verdict: 'Not a Counterexample',
      input: holds.shown,
      output: holds.result,
    });
  });
}
