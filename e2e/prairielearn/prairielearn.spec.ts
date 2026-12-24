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
 * The example questions: purplex-debug-fix (auto-grade, the default),
 * purplex-debug-fix-manual (auto-grade="false"), purplex-debug-fix-full
 * (auto-grade-on="full"), purplex-debug-fix-one-variant (singleVariant), all
 * on the embed example-debug-fix, and purplex-eipl.
 *
 * Each test signs in to PrairieLearn as a new student (development-mode
 * login), so it gets its own assessment instance, variants and Purplex
 * account. PrairieLearn never talks to Purplex: the launch and the score
 * token travel through the student's browser, and PrairieLearn's grade()
 * checks the token with the shared secret.
 */

import { createHmac } from 'node:crypto';
import { test, expect, Browser, Frame, Page, Route } from '@playwright/test';
import { setAceEditorValue } from '../helpers/ace-editor';

const PL = 'http://localhost:3000';
// The Purplex address the browser uses (as in prairielearn.sh).
const PURPLEX = process.env.PURPLEX_ORIGIN ?? 'http://localhost:5173';
const GRADING_TIMEOUT = 60_000;
// How long the Purplex frame waits for a launch before it says so
// (launchTimeout in purplex/client/src/embed/EmbedApp.vue).
const LAUNCH_WAIT = 20_000;

const AUTO = 'Fix the function (Purplex Debug-fix)';
const MANUAL = 'Fix the function, Save & Grade by hand (Purplex Debug-fix)';
// singleVariant: the question stays open after a graded submission.
const ONE_VARIANT = 'Fix the function, keep submitting (Purplex Debug-fix)';
const FULL_ONLY = 'Fix the function, full score only (Purplex Debug-fix)';

// Passes one of the problem's two tests (n=1), so Purplex scores it 50%.
const HALF_SUM_TO_N = ['def sum_to_n(n):', '    return 1'].join('\n');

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

/** A link named `title`, after any number PrairieLearn puts first ("HW1.1."). */
function titled(title: string): RegExp {
  return new RegExp(`(^|\\s)${title.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`);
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
  await page.getByRole('link', { name: titled(title) }).click();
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

/** The frame has taken the launch: its consent screen shows. */
async function launched(page: Page): Promise<Frame> {
  const frame = await purplexFrame(page);
  await expect(frame.getByText('recorded under your PrairieLearn account')).toBeVisible({
    timeout: 20_000,
  });
  return frame;
}

/** Consent (research optional, ticked) once, then submit `code` in the frame. */
async function submitInFrame(page: Page, code: string): Promise<void> {
  const frame = await purplexFrame(page);
  const consent = frame.locator('input[name="research_use"]');
  await expect(consent.or(frame.locator('.embed-problem'))).toBeVisible({ timeout: 20_000 });
  if (await consent.isVisible()) {
    await consent.check();
    await frame.getByRole('button', { name: 'Continue' }).click();
  }
  await expect(frame.locator('.embed-problem')).toBeVisible({ timeout: 15_000 });
  await setAceEditorValue(frame, '#codeEditor', code);
  await frame.locator('#submitButton').click();
}

/** Manual flow: solve in the frame and wait until the element has the token. */
async function solveDebugFix(page: Page): Promise<string> {
  await launched(page);
  await submitInFrame(page, FIXED_SUM_TO_N);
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

/** PrairieLearn's Save & Grade and Save buttons of the question. */
function gradeButton(page: Page) {
  return page.locator('form.question-form button[name="__action"][value="grade"]');
}
function saveButton(page: Page) {
  return page.locator('form.question-form button[name="__action"][value="save"]');
}

/** All submissions PrairieLearn shows for this variant. */
function submissions(page: Page) {
  return page.locator('[data-testid="submission-block"]');
}

/**
 * A well-formed score token for this student, variant and question, signed
 * with a guessed secret: the element relays it, grade() refuses it.
 */
function forgedToken(uid: string, launch: Record<string, unknown>, score: number): string {
  const claims = {
    v: 1,
    kid: 'e2e-pl-docker-key',
    embed: 'example-debug-fix',
    uid,
    variant: launch.variant,
    question: launch.question,
    course_instance: '',
    assessment: '',
    nonce: launch.nonce,
    submission: '00000000-0000-0000-0000-000000000000',
    score,
    iat: Math.floor(Date.now() / 1000),
  };
  const sorted = Object.fromEntries(Object.entries(claims).sort(([a], [b]) => (a < b ? -1 : 1)));
  const body = Buffer.from(JSON.stringify(sorted)).toString('base64url');
  const key = createHmac('sha256', 'a-guessed-secret-of-plenty-of-characters')
    .update('purplex.pl.score.v1')
    .digest();
  const mac = createHmac('sha256', key).update(`pxs1.${body}`).digest('base64url');
  return `pxs1.${body}.${mac}`;
}

/** Post a score report from the Purplex frame's own window (right origin). */
async function reportFromFrame(frame: Frame, score: number, token: string): Promise<void> {
  await frame.evaluate(
    ([value, scoreToken]) => {
      window.parent.postMessage(
        { subject: 'SPLICE.reportScoreAndState', score: value, score_token: scoreToken },
        '*',
      );
    },
    [score, token] as const,
  );
}

const FALLBACK = 'Purplex result received: 100%. Press Save & Grade to record your score.';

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

  test('manual flow (auto-grade="false"): the student presses Save & Grade', async ({
    browser,
  }) => {
    const { context, page, uid } = await openQuestion(browser, MANUAL);

    // What the element received from PrairieLearn, as it signed it: the
    // student's uid and the variant seed (#227). The launch is page data,
    // never part of the iframe's address.
    const root = page.locator('.pl-purplex');
    const launch = (await root.getAttribute('data-launch')) ?? '';
    expect(claimsOf(launch)).toMatchObject({
      embed: 'example-debug-fix',
      uid,
      question: 'purplex-debug-fix-manual',
    });
    expect(String(claimsOf(launch).variant)).toMatch(/^\d+$/);
    const src = (await page.locator('iframe.pl-purplex-frame').getAttribute('src')) ?? '';
    expect(src).toBe(`${PURPLEX}/embed/example-debug-fix/`);
    expect(src).not.toContain(launch.split('.')[1]);
    await expect(root).not.toHaveAttribute('data-auto-grade');
    await expect(gradeButton(page)).toBeVisible();
    await expect(saveButton(page)).toBeVisible();

    // Nothing to grade yet: a format error, not a zero.
    await saveAndGrade(page);
    await expect(page.getByText('No Purplex result yet.').first()).toBeVisible();
    const before = await submissions(page).count();

    const token = await solveDebugFix(page);
    expect(token).toMatch(/^pxs1\./);
    expect(claimsOf(token)).toMatchObject({ uid, score: 100, embed: 'example-debug-fix' });
    // Nothing is submitted until the student presses the button.
    await page.waitForTimeout(3_000);
    await expect(submissions(page)).toHaveCount(before);
    await expect(gradeButton(page)).toBeVisible();

    await saveAndGrade(page);
    await expect(latestSubmission(page)).toContainText('Purplex score: 100%.');
    await expect(submissionScore(page)).toHaveText('100%');
    await context.close();
  });

  test('auto-grade (the default): the score is recorded without pressing Save & Grade', async ({
    browser,
  }) => {
    const { context, page } = await openQuestion(browser, AUTO);
    await expect(page.locator('.pl-purplex')).toHaveAttribute('data-auto-grade', 'any');
    // The buttons are there but hidden; the element says what will happen.
    await expect(gradeButton(page)).toHaveCount(1);
    await expect(gradeButton(page)).toBeHidden();
    await expect(saveButton(page)).toBeHidden();
    await expect(page.locator('.pl-purplex-status')).toHaveText(
      'Work on the problem in the frame. Your Purplex result is recorded here automatically.',
    );
    await expect(submissions(page)).toHaveCount(0);

    await launched(page);
    await submitInFrame(page, FIXED_SUM_TO_N);

    // No click: the element pressed Save & Grade, PrairieLearn graded once.
    await expect(latestSubmission(page)).toContainText('Purplex score: 100%.', {
      timeout: GRADING_TIMEOUT,
    });
    await expect(submissionScore(page)).toHaveText('100%');
    await expect(submissions(page)).toHaveCount(1);
    await context.close();
  });

  test('after an auto-grade the page shows the answer, its result and that it is saved', async ({
    browser,
  }) => {
    // Two gradings and three page loads.
    test.slow();
    const { context, page } = await openQuestion(browser, ONE_VARIANT);
    await launched(page);
    await submitInFrame(page, HALF_SUM_TO_N);

    // Said while it is happening; the page is then replaced.
    const saving = page.locator('.pl-purplex-saving');
    await expect(saving).toHaveText('Saving your score to PrairieLearn…', {
      timeout: GRADING_TIMEOUT,
    });
    await expect(submissions(page)).toHaveCount(1, { timeout: GRADING_TIMEOUT });
    await expect(submissionScore(page)).toHaveText('50%');
    await expect(saving).toHaveCount(0);
    await expect(page.locator('.pl-purplex-notice')).toHaveText('Saved to PrairieLearn: 50%.');
    await expect(page.locator('.pl-purplex-notice')).toBeInViewport();
    await expect(page.locator('iframe.pl-purplex-frame')).toHaveClass(/pl-purplex-highlight/, {
      timeout: 20_000,
    });

    // The new frame holds the submitted answer and its result.
    const frame = await purplexFrame(page);
    await expect(frame.locator('#embed-pane-results')).toContainText('Failing Tests (1)');
    const problemTab = frame.locator('#embed-tab-problem');
    if (await problemTab.isVisible()) {
      await problemTab.click();
    }
    await expect(frame.locator('#codeEditor .ace_content')).toContainText('return 1');
    // The whole left pane fits: its submit button is not below the fold.
    await expect
      .poll(() =>
        frame.locator('#embed-pane-problem').evaluate((p) => p.scrollHeight - p.clientHeight),
      )
      .toBeLessThanOrEqual(1);

    // A plain visit neither claims a save nor scrolls.
    await page.goto(page.url());
    await expect((await purplexFrame(page)).locator('.embed-problem')).toBeVisible({
      timeout: 20_000,
    });
    await expect(page.locator('.pl-purplex-notice')).toHaveCount(0);
    expect(await page.evaluate(() => window.scrollY)).toBe(0);

    // A full score: PrairieLearn's empty "Correct answer" panel stays away.
    await submitInFrame(page, FIXED_SUM_TO_N);
    await expect(submissions(page)).toHaveCount(2, { timeout: GRADING_TIMEOUT });
    await expect(submissionScore(page)).toHaveText('100%');
    await expect(page.locator('.answer-body')).toBeHidden();
    await context.close();
  });

  test('a page left before the score was saved says that the result is not recorded', async ({
    browser,
  }) => {
    test.slow();
    const { context, page } = await openQuestion(browser, ONE_VARIANT);
    // The student leaves while "Saving…" shows: the submit never goes out.
    let posts = 0;
    const block = async (route: Route) => {
      if (route.request().method() === 'POST') {
        posts += 1;
        await route.abort();
        return;
      }
      await route.continue();
    };
    await page.route('**/instance_question/**', block);
    await launched(page);
    await submitInFrame(page, HALF_SUM_TO_N);
    await expect(page.locator('.pl-purplex-saving')).toBeVisible({ timeout: GRADING_TIMEOUT });
    // PrairieLearn asks about leaving with unsaved changes: they leave.
    page.once('dialog', (dialog) => void dialog.accept());
    await page.reload();
    expect(posts).toBe(0);
    await page.unroute('**/instance_question/**', block);

    await expect(page.locator('.pl-purplex-notice')).toHaveText(
      'This result is not recorded in PrairieLearn. Submit again in the frame to record it.',
      { timeout: 20_000 },
    );
    const frame = await purplexFrame(page);
    await expect(frame.locator('#embed-pane-results')).toContainText('Failing Tests (1)');
    await expect(submissions(page)).toHaveCount(0);

    // Submitting again records it.
    const problemTab = frame.locator('#embed-tab-problem');
    if (await problemTab.isVisible()) {
      await problemTab.click();
    }
    await submitInFrame(page, FIXED_SUM_TO_N);
    await expect(submissions(page)).toHaveCount(1, { timeout: GRADING_TIMEOUT });
    await expect(page.locator('.pl-purplex-notice')).toHaveText('Saved to PrairieLearn: 100%.');
    await context.close();
  });

  test('auto-grade-on="full": a lower score shows the buttons, a full score auto-grades', async ({
    browser,
  }) => {
    const { context, page } = await openQuestion(browser, FULL_ONLY);
    await expect(page.locator('.pl-purplex')).toHaveAttribute('data-auto-grade', 'full');
    await expect(gradeButton(page)).toBeHidden();

    // 50%: not submitted, the buttons come back so the student can record it.
    await launched(page);
    await submitInFrame(page, HALF_SUM_TO_N);
    await expect(page.locator('.pl-purplex-status')).toHaveText(
      'Purplex result received: 50%. Press Save & Grade to record this score, or improve it in the frame: a full score is recorded automatically.',
      { timeout: GRADING_TIMEOUT },
    );
    await expect(gradeButton(page)).toBeVisible();
    await expect(saveButton(page)).toBeVisible();
    await page.waitForTimeout(3_000);
    await expect(submissions(page)).toHaveCount(0);

    // The student records the partial score by hand.
    await saveAndGrade(page);
    await expect(latestSubmission(page)).toContainText('Purplex score: 50%.');
    await expect(submissionScore(page)).toHaveText('50%');

    // A new variant: a full score is recorded with no click.
    await page.getByRole('link', { name: 'Try a new variant' }).click();
    await expect(page.locator('.pl-purplex')).toBeVisible();
    await expect(gradeButton(page)).toBeHidden();
    await submitInFrame(page, FIXED_SUM_TO_N);
    await expect(latestSubmission(page)).toContainText('Purplex score: 100%.', {
      timeout: GRADING_TIMEOUT,
    });
    await expect(submissionScore(page)).toHaveText('100%');
    await context.close();
  });

  test('auto-grade falls back to the buttons when the submit is blocked', async ({ browser }) => {
    const { context, page, uid } = await openQuestion(browser, AUTO);
    const launch = claimsOf((await page.locator('.pl-purplex').getAttribute('data-launch')) ?? '');
    const frame = await launched(page);
    await expect(gradeButton(page)).toBeHidden();

    // Something on the page cancels the question form's submit.
    await page.evaluate(() => {
      document
        .querySelector('form.question-form')
        ?.addEventListener('submit', (event) => event.preventDefault());
    });
    await reportFromFrame(frame, 1, forgedToken(uid, launch, 100));

    await expect(page.locator('.pl-purplex-status')).toHaveText(FALLBACK, { timeout: 10_000 });
    // PrairieLearn's own submit handler had swapped the buttons for disabled
    // copies; the page did not submit, so the student gets live buttons.
    await expect(gradeButton(page)).toHaveCount(1);
    await expect(gradeButton(page)).toBeVisible();
    await expect(gradeButton(page)).toBeEnabled();
    await expect(saveButton(page)).toBeEnabled();
    await expect(submissions(page)).toHaveCount(0);
    await expect(page.locator('.pl-purplex-saving')).toHaveCount(0);
    await expect(page.locator('.pl-purplex-notice')).toContainText(
      'Your score was not saved to PrairieLearn.',
    );
    await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible();
    await context.close();
  });

  test('auto-grade falls back to the buttons when Save & Grade is not on the page', async ({
    browser,
  }) => {
    const { context, page, uid } = await openQuestion(browser, AUTO);
    const launch = claimsOf((await page.locator('.pl-purplex').getAttribute('data-launch')) ?? '');
    const frame = await launched(page);
    await expect(saveButton(page)).toBeHidden();

    await gradeButton(page).evaluate((button) => button.remove());
    await reportFromFrame(frame, 1, forgedToken(uid, launch, 100));

    await expect(page.locator('.pl-purplex-status')).toHaveText(FALLBACK);
    await expect(saveButton(page)).toBeVisible();
    await page.waitForTimeout(2_000);
    await expect(submissions(page)).toHaveCount(0);
    await context.close();
  });

  test('auto-grade stands down when the question has another answer input', async ({
    browser,
  }) => {
    const { context, page, uid } = await openQuestion(browser, AUTO);
    const launch = claimsOf((await page.locator('.pl-purplex').getAttribute('data-launch')) ?? '');
    const frame = await launched(page);

    // As if the question also had another element's input.
    await page.evaluate(() => {
      const input = document.createElement('input');
      input.name = 'other_answer';
      document.querySelector('form.question-form .question-body')?.appendChild(input);
    });
    await reportFromFrame(frame, 1, forgedToken(uid, launch, 100));

    await expect(page.locator('.pl-purplex-status')).toHaveText(FALLBACK);
    await expect(gradeButton(page)).toBeVisible();
    await expect(saveButton(page)).toBeVisible();
    await page.waitForTimeout(2_000);
    await expect(submissions(page)).toHaveCount(0);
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

  test('a score forged in the page console earns nothing, auto-grade or not', async ({
    browser,
  }) => {
    const { context, page, uid } = await openQuestion(browser, AUTO);
    const launch = claimsOf((await page.locator('.pl-purplex').getAttribute('data-launch')) ?? '');
    // Wait until the frame has taken the launch (the consent screen shows).
    const frame = await launched(page);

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
    await page.waitForTimeout(1_000);
    await expect(submissions(page)).toHaveCount(0);

    // 2. A well-formed token for this very student, variant and question,
    //    signed with a guessed secret, posted from the Purplex frame's own
    //    console (right window, right origin): the element relays it and
    //    auto-grade presses Save & Grade, but PrairieLearn's grade() refuses
    //    it. Auto-grade only presses the button; it never decides a score.
    await reportFromFrame(frame, 1, forgedToken(uid, launch, 100));
    await expect(latestSubmission(page)).toContainText(NOT_GENUINE, { timeout: GRADING_TIMEOUT });
    await expect(submissionScore(page)).toHaveText('0%');
    await context.close();
  });

  test("staff looking at a student's open question do not sign in to Purplex as that student", async ({
    browser,
  }) => {
    const { context, page, uid } = await openQuestion(browser, AUTO);
    const questionUrl = page.url();
    await context.close();

    // PrairieLearn renders the student's variant for the course owner with
    // the student as the user and editable on, but with no Save buttons:
    // the element's script does not hand the launch over, and auto-grade
    // has nothing to do.
    const staff = await browser.newContext();
    const staffPage = await staff.newPage();
    // An embed session, and anything done with one, goes through /api/.
    const purplexCalls: string[] = [];
    staff.on('request', (request) => {
      if (request.url().startsWith(`${PURPLEX}/api/`)) {
        purplexCalls.push(`${request.method()} ${request.url()}`);
      }
    });
    await staffPage.addInitScript(() => {
      window.addEventListener('message', (event) => {
        if (event.data?.subject === 'SPLICE.getState.response') {
          document.documentElement.setAttribute('data-e2e-host-answered', '');
        }
      });
    });
    await staffPage.goto(`${PL}/pl/dev_login`);
    // The page's clock, so that the test can skip the frame's launch wait:
    // waiting it out for real leaves too little of the test's 30 seconds.
    await staffPage.clock.install();
    await staffPage.goto(questionUrl);
    const launch = claimsOf(
      (await staffPage.locator('.pl-purplex').getAttribute('data-launch')) ?? '',
    );
    expect(launch.uid).toBe(uid);
    await expect(staffPage.locator('button[name="__action"][value="grade"]')).toHaveCount(0);
    const frame = await purplexFrame(staffPage);
    // The element hands a launch over, if at all, in the same step in which it
    // answers the frame's SPLICE.getState. Skip the wait only after that.
    await expect(frame.locator('html[data-e2e-host-answered]')).toHaveCount(1);
    await expect(staffPage.locator('.pl-purplex[data-launched]')).toHaveCount(0);
    await staffPage.clock.fastForward(LAUNCH_WAIT);
    await expect(frame.getByRole('alert')).toHaveText(
      'Open this problem from its PrairieLearn page.',
    );
    await expect(staffPage.locator('.pl-purplex[data-launched]')).toHaveCount(0);
    await expect(staffPage.locator('.pl-purplex[data-auto-grade-active]')).toHaveCount(0);
    expect(purplexCalls).toEqual([]);
    await staff.close();
  });

  test('a genuine token replayed on another variant earns nothing', async ({ browser }) => {
    const { context, page } = await openQuestion(browser, MANUAL);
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

  test('instructor question preview auto-grades too', async ({ browser }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    await page.goto(`${PL}/pl/dev_login`);
    await page.goto(`${PL}${courseInstancePath}/instructor/course_admin/questions`);
    // The course's question list names questions by id.
    await page.getByRole('link', { name: 'purplex-debug-fix', exact: true }).click();
    await expect(page.locator('.pl-purplex')).toBeVisible();
    await expect(gradeButton(page)).toBeHidden();
    // The development owner is the same account every run: consent may
    // already be on record, so the frame may open on the problem directly.
    await submitInFrame(page, FIXED_SUM_TO_N);
    await expect(latestSubmission(page)).toContainText('Purplex score: 100%.', {
      timeout: GRADING_TIMEOUT,
    });
    await context.close();
  });
});
