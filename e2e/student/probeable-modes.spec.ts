/**
 * E2E Tests: timed refill and the ask-first reminder, on both probeable types.
 *
 * Problem set e2e-probeable (seed_e2e_data._seed_probeable_workflows):
 *   p=9  e2e-probeable-refill         add(a, b),  timed, 1 question, back after 10 s
 *   p=10 e2e-probeable-spec-refill    square(x),  the same, probeable_spec
 *   p=11 e2e-probeable-reminder       add(a, b),  explore, ask-first reminder
 *   p=12 e2e-probeable-spec-reminder  square(x),  the same, probeable_spec
 *
 * The countdown is driven with Playwright's clock: the page must allow asking
 * again by itself, with no reload and no request. The server keeps its own
 * clock, so its side is polled until it agrees.
 */

import { test, expect, Page } from '@playwright/test';
import { setAceEditorValue } from '../helpers/ace-editor';
import { expectArgsEditable, fillProbeArgs } from '../helpers/probe';
import { codeFeedback, probe } from '../helpers/selectors';
import {
  apiAsUser,
  enrollUser,
  freshStudent,
  FreshUser,
  grantAiConsent,
  injectUser,
} from '../helpers/users';

const SET_URL = '/courses/CS101-2024/problem-set/e2e-probeable';
const RULE = '.probe-panel .probe-rule';
const DIALOG = '[role="alertdialog"]';
const GRADE_TIMEOUT = 90_000;

const CODE = {
  editor: '#codeEditor',
  answer: 'def add(a, b):\n    return a + b',
  // Not the default question (the sample test case), which is free
  first: { args: '1, 4', result: '5' },
  second: { args: '2, 2', result: '4' },
};
const SPEC = {
  editor: '#promptEditor',
  answer: 'Returns the given whole number multiplied by itself squared.',
  first: { args: '5', result: '25' },
  second: { args: '4', result: '16' },
};

async function openProblem(page: Page, label: string, index: number): Promise<FreshUser> {
  const user = freshStudent(label);
  await injectUser(page, user);
  await enrollUser(page, user);
  await grantAiConsent(page, user);
  await page.goto(`${SET_URL}?p=${index}`, { waitUntil: 'networkidle' });
  await expect(page.locator(probe.panel)).toBeVisible({ timeout: 15_000 });
  return user;
}

async function ask(page: Page, question: { args: string; result: string }): Promise<void> {
  await fillProbeArgs(page, question.args);
  await page.locator(probe.button).click();
  await expect(page.locator(probe.result)).toHaveText(question.result, { timeout: 20_000 });
}

/** Bodies of the submissions the page sends from now on. */
function recordSubmits(page: Page): Array<Record<string, unknown>> {
  const bodies: Array<Record<string, unknown>> = [];
  page.on('request', (req) => {
    if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/submit/') {
      bodies.push(req.postDataJSON());
    }
  });
  return bodies;
}

for (const { type, index, slug, problem } of [
  { type: 'probeable_code', index: 9, slug: 'e2e-probeable-refill', problem: CODE },
  { type: 'probeable_spec', index: 10, slug: 'e2e-probeable-spec-refill', problem: SPEC },
]) {
  test(`Timed refill (${type}): counts down, then asking works again without a reload`, async ({
    page,
  }) => {
    test.setTimeout(60_000); // the server's own 10 s refill, after loading the app
    await page.clock.install();
    const user = await openProblem(page, `timed-${type}`, index);
    await expect(page.locator(RULE)).toHaveText('1 question; it comes back after 10 s');

    await ask(page, problem.first);
    await expect(page.locator(RULE)).toHaveText(
      /^1 question; it comes back after 10 s \(next in 0:(10|0\d)\)$/,
    );
    await expect(page.locator(probe.badge)).toHaveText('· 0 left');
    await expect(page.locator(probe.button)).toBeDisabled();
    await expectArgsEditable(page, false);

    // No question left never touches the answer.
    await setAceEditorValue(page, problem.editor, problem.answer);
    await expect(page.locator('#submitButton')).toBeEnabled();

    const requests: string[] = [];
    page.on('request', (req) => requests.push(new URL(req.url()).pathname));
    await page.clock.fastForward(10_000);
    await expectArgsEditable(page, true);
    await expect(page.locator(RULE)).toHaveText('1 question; it comes back after 10 s');
    expect(requests.filter((path) => path.includes('/probe/'))).toEqual([]);

    // The server's clock was not moved: wait for its own refill.
    await expect
      .poll(
        async () => (await apiAsUser(page, user, 'GET', `/api/problems/${slug}/probe/status/`)).data.can_probe,
        { timeout: 20_000 },
      )
      .toBe(true);
    await ask(page, problem.second);
    await expect(page.locator(probe.historyButton)).toHaveText('History (2)');
  });
}

for (const { type, index, problem } of [
  { type: 'probeable_code', index: 11, problem: CODE },
  { type: 'probeable_spec', index: 12, problem: SPEC },
]) {
  test(`Ask-first reminder (${type}): asks once, and "Submit anyway" submits`, async ({ page }) => {
    test.setTimeout(150_000); // two graded submissions
    await openProblem(page, `reminder-${type}`, index);
    const submits = recordSubmits(page);
    const submit = page.locator('#submitButton');
    const dialog = page.locator(DIALOG);

    // Submitting without a question: one confirmation, focus on Cancel.
    await setAceEditorValue(page, problem.editor, problem.answer);
    await submit.click();
    await expect(dialog).toContainText(
      'You have not asked the client anything since your last attempt. Submit anyway?',
    );
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused();

    // Escape goes back, with focus where it was and nothing sent.
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(submit).toBeFocused();
    expect(submits).toEqual([]);

    // Keyboard only: open again, Tab to "Submit anyway", Enter.
    await page.keyboard.press('Enter');
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(dialog.getByRole('button', { name: 'Submit anyway' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page.locator(codeFeedback.ladder)).toBeVisible({ timeout: GRADE_TIMEOUT });
    await expect(dialog).toHaveCount(0);
    expect(submits.map((body) => body.probe_reminder)).toEqual(['accepted']);

    // After a question the next submission goes straight through.
    await expect(submit).toBeEnabled();
    await ask(page, problem.first);
    const response = page.waitForResponse(
      (resp) => new URL(resp.url()).pathname === '/api/submit/',
      { timeout: GRADE_TIMEOUT },
    );
    await submit.click();
    expect((await response).ok()).toBe(true);
    await expect(dialog).toHaveCount(0);
    expect(submits.map((body) => body.probe_reminder)).toEqual(['accepted', 'not_shown']);
  });
}
