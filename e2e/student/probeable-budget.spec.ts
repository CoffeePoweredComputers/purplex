/**
 * E2E Tests: probe budgets on probeable_code problems.
 *
 * Problem set e2e-probeable (seed_e2e_data._seed_probeable_workflows):
 *   p=0 e2e-probeable-timed    add(a, b), probe_mode "timed",    max_probes 3,
 *                              one probe back every 10 minutes
 *   p=1 e2e-probeable-cooldown add(a, b), probe_mode "cooldown", max_probes 2,
 *                              refill 2 probes after 1 submission
 *   p=6 e2e-probeable-cooldown-2 add(a, b), probe_mode "cooldown", max_probes 1,
 *                              refill 1 probe after 2 submissions
 *
 * Budgets live in Redis per (problem, user) with no reset, so every test runs
 * as a fresh student (e2e/helpers/users.ts).
 *
 * UI facts this spec relies on (ProbePanel.vue / useProbeState.ts):
 *   - The remaining-count badge is rendered inside the Probe button only while
 *     the current inputs are not a previous probe. After a probe the inputs
 *     keep their values, so the button switches to "Already asked"; the spec
 *     enters new values before it reads the badge.
 *   - The box of a fresh student holds the default question, add(1, 2): asking it
 *     spends nothing, so the specs ask other questions.
 *   - A duplicate input is answered from the client-side history: no request.
 *   - The arguments are typed into one call line (#probe-args) as `a=1, b=2`;
 *     once probes are exhausted it is contenteditable="false" + aria-disabled.
 */

import { test, expect, Page, Response } from '@playwright/test';
import { navigateAsFreshStudent, freshStudent, injectUser, enrollUser } from '../helpers/users';
import { submitCodeAndWait } from '../helpers/submission';
import { probe } from '../helpers/selectors';
import { expectArgsEditable, fillProbeArgs } from '../helpers/probe';

const SET_URL = '/courses/CS101-2024/problem-set/e2e-probeable';
const TIMED_URL = `${SET_URL}?p=0`;
const COOLDOWN_URL = `${SET_URL}?p=1`;
const COOLDOWN_2_URL = `${SET_URL}?p=6`;
const RULE = '.probe-panel .probe-rule';
const COUNTING_RULE =
  /^3 questions; one comes back every 10 min \(next in (10:00|9:\d\d)\)$/;
// Fresh students start with the sample test case add(1, 2) in the box, which is free
const FREE_HINT = 'This starting question is free.';
const ADD_SOLUTION = 'def add(a, b):\n    return a + b';

function isProbePost(resp: Response, slug: string): boolean {
  return (
    resp.request().method() === 'POST' &&
    new URL(resp.url()).pathname === `/api/problems/${slug}/probe/`
  );
}

/** Wait until the probe panel and its add(a, b) call line are on screen. */
async function waitForProbePanel(page: Page): Promise<void> {
  await expect(page.locator(probe.panel)).toBeVisible({ timeout: 15_000 });
  await expect(page.locator('.probe-panel .fn-name')).toHaveText('add');
  await expect(page.locator(probe.argsLine)).toBeVisible();
}

/** Type add(a=<a>, b=<b>) into the call line. */
async function fillArgs(page: Page, a: string, b: string): Promise<void> {
  await fillProbeArgs(page, `a=${a}, b=${b}`);
}

/**
 * Probe add(a, b) through the UI, assert the inline result, and return the
 * probe POST response body.
 */
async function probeAdd(
  page: Page,
  slug: string,
  a: string,
  b: string,
  expected: string,
): Promise<any> {
  await fillArgs(page, a, b);
  const button = page.locator(probe.button);
  await expect(button).toBeEnabled();
  const responsePromise = page.waitForResponse((resp) => isProbePost(resp, slug));
  await button.click();
  const response = await responsePromise;
  expect(response.status()).toBe(200);
  const body = await response.json();
  expect(body.success).toBe(true);
  expect(body.result).toBe(Number(expected));
  await expect(page.locator(probe.result)).toHaveText(expected);
  await expect(page.locator(probe.result)).toHaveClass(/has-result/);
  return body;
}

/** Assert the badge reads `· N left` with the given status class. */
async function expectBadge(page: Page, remaining: number, statusClass: string): Promise<void> {
  const badge = page.locator(probe.badge);
  await expect(badge).toHaveText(`· ${remaining} left`);
  await expect(badge).toHaveClass(new RegExp(`\\b${statusClass}\\b`));
}

// ---------------------------------------------------------------------------
// A8: timed refill (one question back every 10 minutes: none during a test)
// ---------------------------------------------------------------------------
test.describe('Probe budget: timed refill', () => {
  test('A8 timed refill spends the budget and pauses probing, and a fresh load shows the exhausted state', async ({
    page,
  }) => {
    const slug = 'e2e-probeable-timed';
    await navigateAsFreshStudent(page, 'a8-timed', TIMED_URL);
    await waitForProbePanel(page);

    const probePosts: string[] = [];
    page.on('request', (req) => {
      if (req.method() === 'POST' && new URL(req.url()).pathname === `/api/problems/${slug}/probe/`) {
        probePosts.push(req.postData() ?? '');
      }
    });

    // Fresh user: full budget, the rule, no history; the box holds the free add(1, 2).
    await expect(page.locator(RULE)).toHaveText('3 questions; one comes back every 10 min');
    await expectBadge(page, 3, 'status-available');
    await expect(page.locator(probe.hint)).toHaveText(FREE_HINT);
    await expect(page.locator(probe.historyButton)).toHaveCount(0);
    await expect(page.locator(probe.result)).toHaveText('?');

    // Probe 1: add(1, 4) -> 5
    const first = await probeAdd(page, slug, '1', '4', '5');
    expect(first.probe_status.remaining).toBe(2);
    expect(first.probe_status.can_probe).toBe(true);

    // Probe 2: add(2, 2) -> 4. The badge is visible once the inputs are new.
    await fillArgs(page, '2', '2');
    await expectBadge(page, 2, 'status-available');
    const second = await probeAdd(page, slug, '2', '2', '4');
    expect(second.probe_status.remaining).toBe(1);

    // A duplicate of (1, 4) shows the cached result and sends nothing.
    const postsBeforeDuplicate = probePosts.length;
    await fillArgs(page, '1', '4');
    const button = page.locator(probe.button);
    await expect(button).toHaveText(/Already asked/);
    await expect(button).toHaveClass(/is-duplicate/);
    await expect(button).toBeDisabled();
    await expect(page.locator(probe.result)).toHaveText('5');
    await expect(page.locator(probe.result)).toHaveClass(/is-cached/);

    // Confirming the duplicate from the keyboard must not probe either.
    await page.locator(probe.argsLine).press('Enter');

    // The duplicate was free: one probe is still left.
    await fillArgs(page, '3', '3');
    await expectBadge(page, 1, 'status-available');
    expect(probePosts.length).toBe(postsBeforeDuplicate);

    // Probe 3: add(3, 3) -> 6 exhausts the budget.
    const third = await probeAdd(page, slug, '3', '3', '6');
    expect(third.probe_status.can_probe).toBe(false);
    expect(third.probe_status.remaining).toBe(0);
    expect(third.probe_status.mode).toBe('timed');

    // Exhausted state without a reload.
    await expect(page.locator(RULE)).toHaveText(COUNTING_RULE);
    await expect(page.locator(probe.button)).toBeDisabled();
    await expectArgsEditable(page, false);
    await expect(page.locator(probe.historyButton)).toHaveText('History (3)');

    // Server-side state survives a fresh load (second tab, same student).
    // Checked before the in-page badge so it is verified even if that fails.
    const freshTab = await page.context().newPage();
    try {
      await freshTab.goto(TIMED_URL, { waitUntil: 'networkidle' });
      await waitForProbePanel(freshTab);
      await expectBadge(freshTab, 0, 'status-exhausted');
      await expect(freshTab.locator(RULE)).toHaveText(COUNTING_RULE);
      await expect(freshTab.locator(probe.button)).toBeDisabled();
      await expectArgsEditable(freshTab, false);
      await expect(freshTab.locator(probe.result)).toHaveText('6');

      // Earlier results stay readable from the history after exhaustion.
      await freshTab.locator(probe.historyButton).click();
      await expect(freshTab.locator(probe.historyModal)).toBeVisible();
      const rows = freshTab.locator(probe.historyRow);
      await expect(rows).toHaveCount(3);
      await expect(rows.locator('.modal-call')).toHaveText(['add(3, 3)', 'add(2, 2)', 'add(1, 4)']);
      await expect(rows.locator('.modal-result')).toHaveText(['6', '4', '5']);
      await freshTab.locator(probe.close).click();
      await expect(freshTab.locator(probe.historyModal)).toHaveCount(0);
    } finally {
      await freshTab.close();
    }

    // Only the three real probes reached the server.
    expect(probePosts.length).toBe(3);

    // The page the student probed from must also show the exhausted count.
    await expectBadge(page, 0, 'status-exhausted');
  });

  test('A8 a duplicate probe confirmed with Enter sends no request and spends no budget', async ({
    page,
  }) => {
    const slug = 'e2e-probeable-timed';
    await navigateAsFreshStudent(page, 'a8-dup-enter', TIMED_URL);
    await waitForProbePanel(page);

    const probePosts: string[] = [];
    page.on('request', (req) => {
      if (req.method() === 'POST' && new URL(req.url()).pathname === `/api/problems/${slug}/probe/`) {
        probePosts.push(req.postData() ?? '');
      }
    });

    const first = await probeAdd(page, slug, '1', '4', '5');
    expect(first.probe_status.remaining).toBe(2);
    expect(probePosts.length).toBe(1);

    // The inputs still hold (1, 4): the panel shows the cached result.
    const button = page.locator(probe.button);
    await expect(button).toHaveText(/Already asked/);
    await expect(button).toBeDisabled();
    await expect(page.locator(probe.result)).toHaveClass(/is-cached/);
    await expect(page.locator(probe.result)).toHaveText('5');

    // Enter in the call line is the keyboard path to "Probe". On a
    // duplicate it must do nothing, like the disabled button.
    await page.locator(probe.argsLine).press('Enter');

    // Budget is server-side: a fresh load shows whether anything was spent.
    await page.reload({ waitUntil: 'networkidle' });
    await waitForProbePanel(page);
    await expectBadge(page, 2, 'status-available');
    await expect(page.locator(probe.historyButton)).toHaveText('History (1)');
    expect(probePosts.length).toBe(1);
  });

  test('A8b timed budgets are per user: a second student starts with the full budget', async ({
    page,
    browser,
  }) => {
    const slug = 'e2e-probeable-timed';
    await navigateAsFreshStudent(page, 'a8b-first', TIMED_URL);
    await waitForProbePanel(page);
    await expectBadge(page, 3, 'status-available');
    const first = await probeAdd(page, slug, '5', '6', '11');
    expect(first.probe_status.remaining).toBe(2);
    await fillArgs(page, '7', '8');
    await expectBadge(page, 2, 'status-available');

    // A different student, in a separate browser context, on the same problem.
    const otherContext = await browser.newContext();
    try {
      const otherPage = await otherContext.newPage();
      const other = freshStudent('a8b-second');
      await injectUser(otherPage, other);
      await enrollUser(otherPage, other);
      await otherPage.goto(TIMED_URL, { waitUntil: 'networkidle' });
      await waitForProbePanel(otherPage);
      await expectBadge(otherPage, 3, 'status-available');
      await expect(otherPage.locator(probe.hint)).toHaveText(FREE_HINT);
      await expect(otherPage.locator(probe.historyButton)).toHaveCount(0);
      await expect(otherPage.locator(probe.result)).toHaveText('?');
    } finally {
      await otherContext.close();
    }

    // The first student's budget is unchanged by the second student.
    await page.reload({ waitUntil: 'networkidle' });
    await waitForProbePanel(page);
    await expectBadge(page, 2, 'status-available');
  });
});

// ---------------------------------------------------------------------------
// A9: cooldown mode
// ---------------------------------------------------------------------------
test.describe('Probe budget: cooldown mode', () => {
  test('A9 cooldown mode refills the budget after a submission', async ({ page }) => {
    // Grading runs the submission in the Docker sandbox.
    test.setTimeout(90_000);
    const slug = 'e2e-probeable-cooldown';
    const refillHint = 'No questions left. Submit 1 more time to ask more.';
    await navigateAsFreshStudent(page, 'a9-cooldown', COOLDOWN_URL);
    await waitForProbePanel(page);

    await expect(page.locator(RULE)).toHaveText('2 questions; submitting gives 2 back');
    await expectBadge(page, 2, 'status-available');
    await expect(page.locator(probe.hint)).toHaveText(FREE_HINT);

    const first = await probeAdd(page, slug, '1', '4', '5');
    expect(first.probe_status.remaining).toBe(1);

    await fillArgs(page, '2', '2');
    await expectBadge(page, 1, 'status-available');
    const second = await probeAdd(page, slug, '2', '2', '4');
    expect(second.probe_status.can_probe).toBe(false);
    expect(second.probe_status.remaining).toBe(0);
    expect(second.probe_status.mode).toBe('cooldown');
    expect(second.probe_status.submissions_to_next_refill).toBe(1);

    await expect(page.locator(probe.hint)).toHaveText(refillHint);
    await expect(page.locator(probe.button)).toBeDisabled();
    await expectArgsEditable(page, false);

    // One submission earns the refill.
    await submitCodeAndWait(page, ADD_SOLUTION);

    // A fresh load of the same problem (second tab, same student) shows the
    // server-side refill. Checked first so it is documented even if the
    // in-page state below is stale.
    const freshTab = await page.context().newPage();
    try {
      await freshTab.goto(COOLDOWN_URL, { waitUntil: 'networkidle' });
      await waitForProbePanel(freshTab);
      await expectBadge(freshTab, 2, 'status-available');
      await expect(freshTab.locator(probe.hint)).toHaveCount(0);
      await expectArgsEditable(freshTab, true);
    } finally {
      await freshTab.close();
    }

    // Without a reload, the page the student submitted from must show the
    // refilled budget too.
    await expect(page.locator(probe.hint)).toHaveCount(0);
    await expectArgsEditable(page, true);
    await fillArgs(page, '3', '3');
    await expectBadge(page, 2, 'status-available');

    // A further probe works and spends from the refilled budget.
    const third = await probeAdd(page, slug, '3', '3', '6');
    expect(third.probe_status.can_probe).toBe(true);
    expect(third.probe_status.remaining).toBe(1);
    await fillArgs(page, '4', '4');
    await expectBadge(page, 1, 'status-available');
  });

  test('A9b the refill hint counts down the submissions still needed', async ({ page }) => {
    // Two graded submissions in the Docker sandbox.
    test.setTimeout(120_000);
    const slug = 'e2e-probeable-cooldown-2';
    await navigateAsFreshStudent(page, 'a9b-cooldown-2', COOLDOWN_2_URL);
    await waitForProbePanel(page);

    await expectBadge(page, 1, 'status-available');
    await expect(page.locator(probe.hint)).toHaveText(FREE_HINT);

    const only = await probeAdd(page, slug, '1', '4', '5');
    expect(only.probe_status.can_probe).toBe(false);
    expect(only.probe_status.remaining).toBe(0);
    expect(only.probe_status.submissions_to_next_refill).toBe(2);
    await expect(page.locator(probe.hint)).toHaveText(
      'No questions left. Submit 2 more times to ask more.',
    );
    await expectArgsEditable(page, false);

    // First submission: one more is still needed, and the budget stays empty.
    await submitCodeAndWait(page, ADD_SOLUTION);
    await expect(page.locator(probe.hint)).toHaveText(
      'No questions left. Submit 1 more time to ask more.',
    );
    await expectArgsEditable(page, false);
    await expect(page.locator(probe.button)).toBeDisabled();
    await expectBadge(page, 0, 'status-exhausted');

    // Second submission earns the refill.
    await submitCodeAndWait(page, ADD_SOLUTION);
    await expect(page.locator(probe.hint)).toHaveCount(0);
    await expectArgsEditable(page, true);
    await fillArgs(page, '2', '2');
    await expectBadge(page, 1, 'status-available');

    const refilled = await probeAdd(page, slug, '2', '2', '4');
    expect(refilled.probe_status.remaining).toBe(0);
    expect(refilled.probe_status.submissions_to_next_refill).toBe(2);
    await expect(page.locator(probe.hint)).toHaveText(
      'No questions left. Submit 2 more times to ask more.',
    );
  });
});
