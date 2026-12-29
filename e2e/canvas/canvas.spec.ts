/**
 * E2E against a real Canvas: the pinned open-source release that
 * e2e/canvas/canvas.sh runs in Docker. Local only, in no CI job; the mock
 * platform (e2e/embed/lti.spec.ts) stands in for it there.
 *
 *   e2e/canvas/canvas.sh build && e2e/canvas/canvas.sh start   # once
 *   e2e/canvas/canvas.sh token
 *   # Purplex, see "A local Canvas" in docs/integrations/LTI.md: Django, Vite,
 *   # a real Celery worker and beat, LTI on, mock AI, the sandbox image
 *   e2e/canvas/canvas.sh provision
 *   python manage.py seed_e2e_lti ~/.cache/purplex-canvas/state/provision.json
 *   npx playwright test --project=canvas
 *
 * Every test has a student of its own, except the teacher's. What Canvas has
 * is read through its REST API, never off its pages. Grades that Canvas
 * refused for a while take Purplex up to four minutes to send again, so the
 * whole file takes about eight.
 */

import { expect, type Frame, type Page, test } from '@playwright/test';
import {
  answerConsent,
  BUGGY_SUM_TO_N,
  expectGradeLine,
  expectProblem,
  expectRefused,
  FIXED_SUM_TO_N,
  HALF_RIGHT_SUM_TO_N,
  submitCode,
} from '../embed/ltiFrame';
import { getCanvasLink } from '../helpers/canvasLink';
import {
  adminRows,
  assignmentOf,
  expectPoints,
  gradebook,
  newAssignment,
  newAssignmentAt,
  newStudent,
  openAssignment,
  openPurplexAdmin,
  type Person,
  provision,
  setDeveloperKey,
  setPublished,
  signIn,
  studentsWithSubmissions,
  toolFrame,
  toolIframe,
  whilePaused,
} from './canvas';

const MCQ = 'canvas-mcq';
const REFUTE = 'canvas-refute';
const DEBUGFIX = 'canvas-debugfix';
const EIPL = 'canvas-eipl';

const RIGHT = 'A named storage location in memory';
const WRONG = 'A type of loop';

const PREVIEW = 'Preview: no score is sent to your course site.';
const RETRYING =
  'Your score has not reached your course site yet. It will be sent again automatically.';
const sent = (percent: number) => `Your course site has your best score so far: ${percent}%.`;

/** A refused grade is due again after a minute, a platform in trouble is left
 *  alone for one, and beat looks every minute. */
const RECOVERY_TIMEOUT = 240_000;

test.describe.configure({ timeout: 180_000 });

/** Do `work`, which gets something graded, and wait until Purplex tells the
 *  page that the grade is `state`: nothing more is on its way then. */
async function whenGrade(
  state: 'sent' | 'retrying' | 'preview',
  frame: Frame,
  work: () => Promise<void>,
): Promise<void> {
  const told = frame.page().waitForResponse(
    async (response) =>
      response.url().includes('/api/embed/lti/grade/') &&
      ((await response.json()) as { state: string }).state === state,
    { timeout: 90_000 },
  );
  await work();
  await told;
}

async function answerMcq(frame: Frame, answer: string, result: string): Promise<void> {
  await frame.locator('.mcq-option').filter({ hasText: answer }).click();
  const graded = frame.page().waitForResponse((response) => response.url().includes('/api/submit/'));
  await frame.locator('#submitButton').click();
  expect((await graded).ok()).toBe(true);
  await expect(frame.locator('.mcq-feedback .result-banner')).toContainText(result);
}

/** A new student, signed in, with the problem of an assignment open. */
async function studentAt(page: Page, assignment: number) {
  const student = await newStudent();
  await signIn(page, student);
  const { frame, sub } = await openAssignment(page, assignment);
  await answerConsent(frame);
  return { student, frame, sub };
}

test.describe('grades in the gradebook', () => {
  test('MCQ: a right answer gets full points @browsers', async ({ page }) => {
    const assignment = assignmentOf(MCQ);
    const { student, frame } = await studentAt(page, assignment);
    expect((await gradebook(student, assignment)).score).toBeNull();

    await whenGrade('sent', frame, () => answerMcq(frame, RIGHT, 'Score: 100%'));
    await expectGradeLine(frame, sent(100));
    expect(await expectPoints(student, assignment, 10)).toMatchObject({ attempt: 1, late: false });
  });

  test('MCQ: a first wrong answer gets 0, a right one raises it, a wrong one leaves it', async ({
    page,
  }) => {
    const assignment = assignmentOf(MCQ);
    const { student, frame } = await studentAt(page, assignment);

    await whenGrade('sent', frame, () => answerMcq(frame, WRONG, 'Score: 0%'));
    await expectPoints(student, assignment, 0);
    await whenGrade('sent', frame, () => answerMcq(frame, RIGHT, 'Score: 100%'));
    await expectPoints(student, assignment, 10);
    await whenGrade('sent', frame, () => answerMcq(frame, WRONG, 'Score: 0%'));
    // All of it is one attempt for Canvas.
    expect(await gradebook(student, assignment)).toMatchObject({ score: 10, attempt: 1 });
    await expectGradeLine(frame, sent(100));
  });

  test('Refute: a counterexample gets full points', async ({ page }) => {
    const assignment = assignmentOf(REFUTE);
    const { student, frame } = await studentAt(page, assignment);
    await frame.locator('#param-x').fill('-5');
    await frame.locator('.refute-input .test-btn').click();
    await expect(frame.locator('.refute-input .attempt-row .badge-success')).toBeVisible({
      timeout: 30_000,
    });
    await whenGrade('sent', frame, () =>
      frame.locator('.refute-input .submit-button').click(),
    );
    await expect(frame.locator('.refute-feedback .result-banner--success')).toBeVisible();
    await expectPoints(student, assignment, 10);
  });

  test('Debug-fix: graded by the worker, half the points, then all @browsers', async ({ page }) => {
    const assignment = assignmentOf(DEBUGFIX);
    const { student, frame } = await studentAt(page, assignment);

    await whenGrade('sent', frame, () => submitCode(frame, HALF_RIGHT_SUM_TO_N, '1 Failing'));
    await expectGradeLine(frame, sent(50));
    expect(await gradebook(student, assignment)).toMatchObject({ score: 5, attempt: 1 });

    await whenGrade('sent', frame, () => submitCode(frame, FIXED_SUM_TO_N, '0 Failing'));
    await expectPoints(student, assignment, 10);
    await whenGrade('sent', frame, () => submitCode(frame, BUGGY_SUM_TO_N, '1 Failing'));
    expect(await gradebook(student, assignment)).toMatchObject({ score: 10, attempt: 1 });
  });

  test('EiPL: a right explanation that goes line by line gets half', async ({ page }) => {
    const assignment = assignmentOf(EIPL);
    const student = await newStudent();
    await signIn(page, student);
    const { frame } = await openAssignment(page, assignment);
    await expect(frame.locator('input[name="ai_processing"]')).toBeVisible({ timeout: 15_000 });
    await frame.locator('input[name="ai_processing"]').check();
    await answerConsent(frame);

    await frame.locator('#promptEditor .ace_text-input').first().focus();
    await page.keyboard.type(
      'It sets total to zero, then goes over the numbers, adds each one to total, and returns it.',
      { delay: 5 },
    );
    await whenGrade('sent', frame, () => frame.locator('#submitButton').click());
    // Every version of the code passes; the explanation is what costs half.
    await expect(frame.getByText('5/5 pass')).toBeVisible();
    await expect(frame.getByText('Too detailed')).toBeVisible();
    await expectGradeLine(frame, sent(50));
    expect((await gradebook(student, assignment)).score).toBe(5);
  });

  test('two students have grades of their own', async ({ page, browser }) => {
    const assignment = assignmentOf(MCQ);
    const first = await studentAt(page, assignment);
    const second = await studentAt(await (await browser.newContext()).newPage(), assignment);

    await whenGrade('sent', first.frame, () => answerMcq(first.frame, RIGHT, 'Score: 100%'));
    await whenGrade('sent', second.frame, () => answerMcq(second.frame, WRONG, 'Score: 0%'));
    await expectPoints(second.student, assignment, 0);
    await expectPoints(first.student, assignment, 10);
    await second.frame.page().context().close();
  });

  test('better work is no further attempt of an assignment that allows one', async ({ page }) => {
    const assignment = await newAssignment(MCQ, { allowed_attempts: 1 });
    const { student, frame } = await studentAt(page, assignment);
    await whenGrade('sent', frame, () => answerMcq(frame, WRONG, 'Score: 0%'));
    await whenGrade('sent', frame, () => answerMcq(frame, RIGHT, 'Score: 100%'));
    expect(await expectPoints(student, assignment, 10)).toMatchObject({ attempt: 1 });
  });
});

test('from the link an instructor gets in Purplex to a grade', async ({ page, browser }) => {
  const address = await getCanvasLink(browser, 'e2e-basics', 'What is a variable?', 'Local Canvas');
  const assignment = await newAssignmentAt(address);
  const { student, frame } = await studentAt(page, assignment);
  await whenGrade('sent', frame, () => answerMcq(frame, RIGHT, 'Score: 100%'));
  await expectGradeLine(frame, sent(100));
  await expectPoints(student, assignment, 10);
});

test.describe('the assignment page', () => {
  test('a reload opens the same account with its last submission @browsers', async ({ page }) => {
    const { frame } = await studentAt(page, assignmentOf(DEBUGFIX));
    await whenGrade('sent', frame, () => submitCode(frame, FIXED_SUM_TO_N, '0 Failing'));

    await page.reload();
    const again = await toolFrame(page);
    await expectProblem(again);
    await expect(again.locator('#codeEditor')).toContainText('range(1, n + 1)', { timeout: 15_000 });
    await expect(again.locator('.test-summary-bar')).toContainText('0 Failing');
    await expectGradeLine(again, sent(100));
  });

  test('the frame gets the height Purplex asks for', async ({ page }) => {
    await studentAt(page, assignmentOf(MCQ));
    await expect(toolIframe(page)).toHaveJSProperty('clientHeight', 560);

    // The options in the address an instructor pasted come through too.
    const taller = await newAssignment(MCQ, {
      external_tool_tag_attributes: {
        url: `${provision().purplex_url}/embed/${MCQ}/?height=700&lang=es`,
        new_tab: false,
      },
    });
    const { frame } = await openAssignment(page, taller);
    await expectProblem(frame);
    await expect(toolIframe(page)).toHaveJSProperty('clientHeight', 700);
    await expect(frame.locator('html')).toHaveAttribute('lang', 'es');
  });

  test('the teacher gets a preview, and nothing is sent', async ({ page, browser }) => {
    const { teacher } = provision().users;
    const assignment = assignmentOf(MCQ);
    await signIn(page, teacher);
    const { frame, sub } = await openAssignment(page, assignment);
    // Asked on the first run of this file only: the teacher stays.
    const consent = frame.locator('input[name="research_use"]');
    await expect(consent.or(frame.locator('.embed-problem'))).toBeVisible({ timeout: 15_000 });
    if (await consent.isVisible()) {
      await answerConsent(frame);
    }
    await expectGradeLine(frame, PREVIEW);
    await whenGrade('preview', frame, () => answerMcq(frame, RIGHT, 'Score: 100%'));
    await expectGradeLine(frame, PREVIEW);

    const admin = await openPurplexAdmin(browser);
    await expect(await adminRows(admin, 'ltiaccount', `q=${sub}`)).toHaveCount(1);
    await expect(await adminRows(admin, 'ltigrade', `q=${sub}`)).toHaveCount(0);
    expect(await studentsWithSubmissions(assignment)).not.toContain(teacher.id);
    await admin.context().close();
  });
});

test.describe('launches that open nothing', () => {
  const LAUNCH = '**/embed/lti/launch/';
  /** Purplex's answer to the launch; Canvas's page may take its time first. */
  const launchAnswer = (page: Page) =>
    page.waitForResponse((response) => response.url().includes('/embed/lti/launch/'), {
      timeout: 60_000,
    });

  test('an id_token sent a second time', async ({ page }) => {
    let first = '';
    await page.route(LAUNCH, async (route) => {
      first = route.request().postData() ?? '';
      await route.continue();
    });
    await studentAt(page, assignmentOf(MCQ));
    expect(first).toContain('id_token=');

    await page.unroute(LAUNCH);
    await page.route(LAUNCH, (route) => route.continue({ postData: first }));
    const answer = launchAnswer(page);
    const { frame } = await openAssignment(page, assignmentOf(MCQ));
    expect((await answer).status()).toBe(403);
    await expectRefused(frame);
  });

  test('a changed state', async ({ page }) => {
    await page.route(LAUNCH, async (route) => {
      const form = new URLSearchParams(route.request().postData() ?? '');
      form.set('state', `${(form.get('state') ?? '').slice(0, -4)}AAAA`);
      await route.continue({ postData: form.toString() });
    });
    const student = await newStudent();
    await signIn(page, student);
    const answer = launchAnswer(page);
    const { frame } = await openAssignment(page, assignmentOf(MCQ));
    const refusal = await answer;
    expect(refusal.status()).toBe(403);
    // Nobody vouches for whose page this is, so no page may frame it.
    expect(await refusal.headerValue('content-security-policy')).toContain("frame-ancestors 'none'");
    await expect(frame.locator('.embed-problem')).toHaveCount(0);
  });
});

test.describe('a grade Canvas does not take at once is held, and sent later', () => {
  test.describe.configure({ timeout: 2 * RECOVERY_TIMEOUT + 180_000 });

  let admin: Page;

  test.beforeEach(async ({ browser }) => {
    admin = await openPurplexAdmin(browser);
    // A grade left behind by a test that broke off may hit the outage first.
    // Purplex then leaves Canvas alone for a minute, and this test's grade
    // would wait its turn without a reason of its own.
    for (const status of ['pending', 'retry']) {
      await expect(async () => {
        const waiting = await adminRows(admin, 'ltigrade', `status__exact=${status}`);
        expect(await waiting.count(), `grades still ${status}`).toBe(0);
      }).toPass({ timeout: RECOVERY_TIMEOUT, intervals: [5_000] });
    }
  });

  test.afterEach(() => admin.context().close());

  /** Staff see in Purplex's admin that the grade is tried again, and why. */
  async function expectHeld(sub: string, reason: string): Promise<void> {
    const grades = await adminRows(admin, 'ltigrade', `q=${sub}`);
    await expect(grades).toHaveCount(1);
    await expect(grades.locator('.field-status')).toHaveText(
      'Refused for now, will be tried again',
    );
    await expect(grades.locator('.field-last_error')).toContainText(reason);
  }

  /** Purplex sends it by itself, and Canvas has full points for one attempt. */
  async function expectRecovered(sub: string, student: Person, assignment: number) {
    await expect(async () => {
      const grades = await adminRows(admin, 'ltigrade', `q=${sub}`);
      expect(await grades.locator('.field-status').innerText()).toBe('Sent');
    }).toPass({ timeout: RECOVERY_TIMEOUT, intervals: [5_000] });
    const entry = await gradebook(student, assignment);
    expect(entry).toMatchObject({ score: 10, attempt: 1 });
    return entry;
  }

  test('the developer key is off for a while', async ({ page }) => {
    const assignment = assignmentOf(MCQ);
    const { student, frame, sub } = await studentAt(page, assignment);
    await setDeveloperKey('off');
    try {
      await whenGrade('retrying', frame, () => answerMcq(frame, RIGHT, 'Score: 100%'));
      await expectGradeLine(frame, RETRYING);
      await expectHeld(sub, '401');
      expect((await gradebook(student, assignment)).score).toBeNull();
    } finally {
      await setDeveloperKey('on');
    }
    await expectRecovered(sub, student, assignment);
  });

  test('the assignment is unpublished for a while', async ({ page }) => {
    const assignment = await newAssignment(MCQ);
    const { student, frame, sub } = await studentAt(page, assignment);
    await setPublished(assignment, false);
    let publishedAt: number;
    try {
      await whenGrade('retrying', frame, () => answerMcq(frame, RIGHT, 'Score: 100%'));
      await expectGradeLine(frame, RETRYING);
      await expectHeld(sub, 'unpublished');
    } finally {
      publishedAt = Date.now();
      await setPublished(assignment, true);
    }
    const { submitted_at } = await expectRecovered(sub, student, assignment);
    // Dated when the student did the work, not when it was sent.
    expect(Date.parse(submitted_at ?? '')).toBeLessThan(publishedAt);
  });

  test('Canvas does not answer for a while', async ({ page }) => {
    const assignment = assignmentOf(MCQ);
    const { student, frame, sub } = await studentAt(page, assignment);
    await whilePaused(async () => {
      await whenGrade('retrying', frame, () => answerMcq(frame, RIGHT, 'Score: 100%'));
      await expectGradeLine(frame, RETRYING);
      await expectHeld(sub, 'No usable answer');
    });
    // Canvas gets to the request it did not answer once it goes on, and then
    // the same score a second time: one attempt all the same.
    await expectRecovered(sub, student, assignment);
  });
});
