/**
 * E2E against a real PrairieLearn: the example course
 * (integrations/prairielearn/example-course) with the pl-purplex element,
 * run in the official PrairieLearn image in local development mode.
 *
 *   e2e/prairielearn/prairielearn.sh start     # PrairieLearn on :3000
 *   npx playwright test --project=prairielearn --retries=0
 *   e2e/prairielearn/prairielearn.sh stop
 *
 * Purplex runs as for the embed tests (Django + Vite on :5173, CELERY_EAGER,
 * DEMO_EMBED_ENABLED and PRAIRIELEARN_EMBED_ENABLED on, seed_e2e_embeds
 * run): the example questions name the embeds example-debug-fix and
 * example-eipl, whose integration admits http://localhost:3000 only.
 *
 * Each test signs in to PrairieLearn as a new student (development-mode
 * login), so it gets its own assessment instance, variants and Purplex
 * account. PrairieLearn never talks to Purplex: the launch and the score
 * token travel through the student's browser, and PrairieLearn's grade()
 * checks the token with the shared secret.
 */

import { createHmac } from 'node:crypto';
import { test, expect, Browser, Frame, Page } from '@playwright/test';
import { setAceEditorValue } from '../helpers/ace-editor';

const PL = 'http://localhost:3000';
const PURPLEX = 'http://localhost:5173';
const GRADING_TIMEOUT = 60_000;

const FIXED_SUM_TO_N = [
  'def sum_to_n(n):',
  '    total = 0',
  '    for i in range(1, n + 1):',
  '        total += i',
  '    return total',
].join('\n');

const NOT_GENUINE = 'This is not a genuine Purplex result, so it gives no credit.';
const MISMATCH = 'This Purplex result was earned by another student, in another variant or for another question';

let courseInstancePath = '';

function uniqueUid(): string {
  return `student-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.edu`;
}

function claimsOf(token: string): Record<string, unknown> {
  return JSON.parse(Buffer.from(token.split('.')[1], 'base64url').toString('utf8'));
}

/** Development-mode login form of PrairieLearn (/pl/login). */
async function signIn(page: Page, uid: string): Promise<void> {
  await page.goto(`${PL}/pl/login`);
  await page.locator('#dev_uid').fill(uid);
  await page.locator('#dev_name').fill('E2E Student');
  await page.locator('button[name="__action"][value="dev_login"]').click();
  await expect(page).toHaveURL(`${PL}/`);
}

/** A new student, signed in, on the question titled `title`. */
async function openQuestion(browser: Browser, title: string) {
  const context = await browser.newContext();
  const page = await context.newPage();
  const uid = uniqueUid();
  await signIn(page, uid);
  // Self-enrolment is on in the example course instance.
  await page.goto(`${PL}${courseInstancePath}/assessments`);
  await page.getByRole('link', { name: 'Purplex problems' }).click();
  await page.getByRole('link', { name: title }).click();
  await expect(page.locator('.pl-purplex')).toBeVisible();
  return { context, page, uid };
}

async function purplexFrame(page: Page): Promise<Frame> {
  const handle = await page.locator('iframe.pl-purplex-frame').elementHandle();
  const frame = await handle?.contentFrame();
  if (!frame) {
    throw new Error('no Purplex iframe');
  }
  return frame;
}

/** Consent (research optional, ticked), fix the code, submit, wait for the result. */
async function solveDebugFix(page: Page): Promise<string> {
  const frame = await purplexFrame(page);
  await expect(frame.getByText('recorded under your PrairieLearn account')).toBeVisible({
    timeout: 20_000,
  });
  await frame.locator('input[name="research_use"]').check();
  await frame.getByRole('button', { name: 'Continue' }).click();
  await expect(frame.locator('.embed-problem')).toBeVisible({ timeout: 15_000 });
  await setAceEditorValue(frame, '#codeEditor', FIXED_SUM_TO_N);
  await frame.locator('#submitButton').click();
  await expect(page.locator('.pl-purplex-status')).toHaveText(
    'Purplex result received: 100%. Press Save & Grade to record it.',
    { timeout: GRADING_TIMEOUT },
  );
  return page.locator('.pl-purplex input[type="hidden"]').inputValue();
}

async function saveAndGrade(page: Page): Promise<void> {
  await page.locator('button[name="__action"][value="grade"]').click();
  await page.waitForLoadState('load');
}

/** The newest submission's panel (PrairieLearn lists the newest first). */
function latestSubmission(page: Page) {
  return page.locator('[data-testid="submission-block"]').first();
}

/** The score badge PrairieLearn gave the newest submission. */
function submissionScore(page: Page) {
  return latestSubmission(page).locator('[data-testid="submission-status"]');
}

test.describe('pl-purplex in a real PrairieLearn', () => {
  test.beforeAll(async ({ browser }) => {
    // As the development-mode course owner: load the course from disk, then
    // find the example course instance.
    const context = await browser.newContext();
    const page = await context.newPage();
    await page.goto(`${PL}/pl/dev_login`);
    await page.goto(`${PL}/pl/loadFromDisk`);
    await expect(page.locator('main')).toContainText('Success', { timeout: 120_000 });
    await page.goto(`${PL}/`);
    const href = await page
      .getByRole('link', { name: 'Example course instance' })
      .getAttribute('href');
    courseInstancePath = (href ?? '').replace(/\/instructor$/, '');
    expect(courseInstancePath).toMatch(/^\/pl\/course_instance\/\d+$/);
    await context.close();
  });

  test('a student answers in Purplex and PrairieLearn records the Purplex score', async ({
    browser,
  }) => {
    const { context, page, uid } = await openQuestion(
      browser,
      'Fix the function (Purplex Debug-fix)',
    );

    // What the element received from PrairieLearn, as it signed it: the
    // student's uid and the variant seed (#227). The launch is page data,
    // never part of the iframe's address.
    const root = page.locator('.pl-purplex');
    const launch = (await root.getAttribute('data-launch')) ?? '';
    expect(claimsOf(launch)).toMatchObject({
      embed: 'example-debug-fix',
      uid,
      question: 'purplex-debug-fix',
    });
    expect(String(claimsOf(launch).variant)).toMatch(/^\d+$/);
    const src = (await page.locator('iframe.pl-purplex-frame').getAttribute('src')) ?? '';
    expect(src).toBe(`${PURPLEX}/embed/example-debug-fix/`);
    expect(src).not.toContain(launch.split('.')[1]);

    // Nothing to grade yet: a format error, not a zero.
    await saveAndGrade(page);
    await expect(page.getByText('No Purplex result yet.').first()).toBeVisible();

    const token = await solveDebugFix(page);
    expect(token).toMatch(/^pxs1\./);
    expect(claimsOf(token)).toMatchObject({ uid, score: 100, embed: 'example-debug-fix' });

    await saveAndGrade(page);
    await expect(latestSubmission(page)).toContainText('Purplex score: 100%.');
    await expect(submissionScore(page)).toHaveText('100%');
    await context.close();
  });

  test('an AI-graded question asks for AI consent inside the frame', async ({ browser }) => {
    const { context, page } = await openQuestion(browser, 'Explain the code (Purplex EiPL)');
    const frame = await purplexFrame(page);
    const ai = frame.locator('input[name="ai_processing"]');
    await expect(ai).toBeVisible({ timeout: 20_000 });
    await expect(frame.getByRole('button', { name: 'Continue' })).toBeDisabled();
    await ai.check();
    await frame.getByRole('button', { name: 'Continue' }).click();
    await expect(frame.locator('.embed-problem')).toBeVisible({ timeout: 15_000 });
    await context.close();
  });

  test('a score forged in the page console earns nothing', async ({ browser }) => {
    const { context, page, uid } = await openQuestion(
      browser,
      'Fix the function (Purplex Debug-fix)',
    );
    const launch = claimsOf((await page.locator('.pl-purplex').getAttribute('data-launch')) ?? '');
    // Wait until the frame has taken the launch (the consent screen shows).
    const frame = await purplexFrame(page);
    await expect(frame.getByText('recorded under your PrairieLearn account')).toBeVisible({
      timeout: 20_000,
    });

    // 1. A score message posted from the page itself, not from the Purplex
    //    frame: the element ignores it.
    await page.evaluate(() => {
      window.postMessage(
        {
          subject: 'SPLICE.reportScoreAndState',
          score: 1,
          score_token: 'pxs1.eyJzY29yZSI6MTAwfQ.AAAA',
        },
        '*',
      );
    });
    await expect(page.locator('.pl-purplex input[type="hidden"]')).toHaveValue('');

    // 2. A well-formed token for this very student, variant and question,
    //    signed with a guessed secret, posted from the Purplex frame's own
    //    console (right window, right origin): the element relays it, and
    //    PrairieLearn's grade() refuses it.
    const claims = {
      v: 1,
      kid: 'e2e-pl-docker-key',
      embed: 'example-debug-fix',
      uid,
      variant: launch.variant,
      question: 'purplex-debug-fix',
      course_instance: '',
      assessment: '',
      nonce: launch.nonce,
      submission: '00000000-0000-0000-0000-000000000000',
      score: 100,
      iat: Math.floor(Date.now() / 1000),
    };
    const sorted = Object.fromEntries(Object.entries(claims).sort(([a], [b]) => (a < b ? -1 : 1)));
    const body = Buffer.from(JSON.stringify(sorted)).toString('base64url');
    const key = createHmac('sha256', 'a-guessed-secret-of-plenty-of-characters')
      .update('purplex.pl.score.v1')
      .digest();
    const mac = createHmac('sha256', key).update(`pxs1.${body}`).digest('base64url');
    const forged = `pxs1.${body}.${mac}`;
    await frame.evaluate((token) => {
      window.parent.postMessage(
        { subject: 'SPLICE.reportScoreAndState', score: 1, score_token: token },
        '*',
      );
    }, forged);
    await expect(page.locator('.pl-purplex input[type="hidden"]')).toHaveValue(forged);
    await expect(page.locator('.pl-purplex-status')).toHaveText(
      'Purplex result received: 100%. Press Save & Grade to record it.',
    );

    await saveAndGrade(page);
    await expect(latestSubmission(page)).toContainText(NOT_GENUINE);
    await expect(submissionScore(page)).toHaveText('0%');
    await context.close();
  });

  test("staff looking at a student's open question do not sign in to Purplex as that student", async ({
    browser,
  }) => {
    const { context, page, uid } = await openQuestion(
      browser,
      'Fix the function (Purplex Debug-fix)',
    );
    const questionUrl = page.url();
    await context.close();

    // PrairieLearn renders the student's variant for the course owner with
    // the student as the user and editable on, but with no Save buttons:
    // the element's script does not hand the launch over.
    const staff = await browser.newContext();
    const staffPage = await staff.newPage();
    await staffPage.goto(`${PL}/pl/dev_login`);
    await staffPage.goto(questionUrl);
    const launch = claimsOf(
      (await staffPage.locator('.pl-purplex').getAttribute('data-launch')) ?? '',
    );
    expect(launch.uid).toBe(uid);
    await expect(staffPage.locator('button[name="__action"][value="grade"]')).toHaveCount(0);
    const frame = await purplexFrame(staffPage);
    await expect(frame.getByRole('alert')).toHaveText(
      'Open this problem from its PrairieLearn page.',
      { timeout: 30_000 },
    );
    await expect(staffPage.locator('.pl-purplex[data-launched]')).toHaveCount(0);
    await staff.close();
  });

  test('a genuine token replayed on another variant earns nothing', async ({ browser }) => {
    const { context, page } = await openQuestion(browser, 'Fix the function (Purplex Debug-fix)');
    const firstVariant = String(
      claimsOf((await page.locator('.pl-purplex').getAttribute('data-launch')) ?? '').variant,
    );
    const token = await solveDebugFix(page);
    await saveAndGrade(page);
    await expect(latestSubmission(page)).toContainText('Purplex score: 100%.');

    // A new variant of the same question, same student.
    await page.getByRole('link', { name: 'Try a new variant' }).click();
    await expect(page.locator('.pl-purplex')).toBeVisible();
    const secondVariant = String(
      claimsOf((await page.locator('.pl-purplex').getAttribute('data-launch')) ?? '').variant,
    );
    expect(secondVariant).not.toBe(firstVariant);

    await page
      .locator('.pl-purplex input[type="hidden"]')
      .evaluate((input: HTMLInputElement, value) => (input.value = value), token);
    await saveAndGrade(page);
    await expect(latestSubmission(page)).toContainText(MISMATCH);
    await expect(submissionScore(page)).toHaveText('0%');
    await context.close();
  });
});
