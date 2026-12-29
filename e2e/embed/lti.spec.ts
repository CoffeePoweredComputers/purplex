/**
 * E2E: an LTI embed on a mock Canvas course page (e2e/embed/ltiPlatform.ts):
 * login, launch and session, consent inside the embed, graded work, relaunch,
 * grades in the course site, and the launches that must open nothing.
 *
 * Prerequisites are those of demo.spec.ts plus LTI_EMBED_ENABLED=true,
 * LTI_ALLOW_HTTP_PLATFORMS=true, LTI_TOOL_BASE_URL=http://localhost:5173, an
 * LTI_TOOL_PRIVATE_KEY (`python manage.py lti_generate_key <file>`) and the
 * platform itself: `node e2e/embed/ltiPlatform.ts`. seed_e2e_embeds registers
 * the platform and creates the embeds.
 *
 * embed-firefox blocks third-party cookies: there the platform's storage is
 * what proves who started a login.
 */

import { expect, Frame, test } from '@playwright/test';
import { setAceEditorValue } from '../helpers/ace-editor';
import { codeFeedback } from '../helpers/selectors';
import { APP_ORIGIN, EMBEDS, embedIframe, expectFrameBlocked, iframeHeight, openHost } from './host';
import {
  answerConsent,
  expectProblem,
  type LaunchOptions,
  newUser,
  openCourse,
  receivedSubjects,
  refuseScores,
  scoresOf,
} from './ltiMock';

const GRADING_TIMEOUT = 60_000;
const NOT_CONFIRMED = 'This page could not confirm who you are. Reload the page to try again.';

const FIXED_SUM_TO_N = [
  'def sum_to_n(n):',
  '    total = 0',
  '    for i in range(1, n + 1):',
  '        total += i',
  '    return total',
].join('\n');

const BUGGY_SUM_TO_N = FIXED_SUM_TO_N.replace('n + 1', 'n');

/** Submit a Debug-fix answer; `failing`: how many tests it must fail. */
async function submitCode(frame: Frame, code: string, failing: string | RegExp): Promise<void> {
  await setAceEditorValue(frame, '#codeEditor', code);
  const graded = frame
    .page()
    .waitForResponse((response) => response.url().includes('/api/submit/'));
  await frame.locator('#submitButton').click();
  expect((await graded).ok()).toBe(true);
  await expect(frame.locator(codeFeedback.summaryBar)).toContainText(failing, {
    timeout: GRADING_TIMEOUT,
  });
}

/** The line that says whether the course site has the grade. */
async function expectGradeLine(frame: Frame, text: string | RegExp): Promise<void> {
  await expect(frame.locator('.embed-grade')).toHaveText(text, { timeout: 15_000 });
}

async function expectRefused(frame: Frame): Promise<void> {
  await expect(frame.getByRole('alert')).toHaveText(NOT_CONFIRMED, { timeout: 15_000 });
  await expect(frame.locator('.embed-problem')).toHaveCount(0);
}

test.describe('LTI embed on a course page', () => {
  test('a student opens it, answers, and finds the work again on the next visit', async ({
    page,
  }) => {
    const user = newUser();
    const frame = await openCourse(page, EMBEDS.ltiDebugfix, { user });

    // No demo notice: a consent screen that names no particular platform.
    await expect(frame.getByText('recorded under your course site account')).toBeVisible({
      timeout: 15_000,
    });
    await expect(frame.getByText('not used for research')).toHaveCount(0);
    await expect(frame.getByText('PrairieLearn')).toHaveCount(0);
    // Debug-fix needs no AI: only the optional research question is asked.
    await expect(frame.locator('input[name="ai_processing"]')).toHaveCount(0);
    await answerConsent(frame);

    // The launch code is gone from the address; the address's options are not.
    expect(frame.url()).toBe(`${APP_ORIGIN}/embed/${EMBEDS.ltiDebugfix}/?theme=light&lang=en`);

    await setAceEditorValue(frame, '#codeEditor', FIXED_SUM_TO_N);
    await frame.locator('#submitButton').click();
    await expect(frame.locator(codeFeedback.summaryBar)).toContainText('0 Failing', {
      timeout: GRADING_TIMEOUT,
    });

    // The course page heard only how tall the frame should be.
    expect(new Set(await receivedSubjects(page))).toEqual(new Set(['lti.frameResize']));
    expect(await iframeHeight(page)).toBeGreaterThanOrEqual(560);

    // The next visit is a new launch of the same person: nothing is asked
    // again, and the answer and its result are there.
    const again = await openCourse(page, EMBEDS.ltiDebugfix, { user });
    await expectProblem(again);
    await expect(again.locator('#codeEditor')).toContainText('range(1, n + 1)', {
      timeout: 15_000,
    });
    await expect(again.locator(codeFeedback.summaryBar)).toContainText('0 Failing');
  });

  test('another student starts afresh', async ({ page }) => {
    const first = await openCourse(page, EMBEDS.ltiMcq, { user: newUser() });
    await answerConsent(first);
    const second = await openCourse(page, EMBEDS.ltiMcq, { user: newUser() });
    await answerConsent(second);
  });

  test('a reload of the course page opens it again', async ({ page }) => {
    const frame = await openCourse(page, EMBEDS.ltiMcq, {
      user: newUser(),
      name: 'Ada Lovelace',
      email: 'ada@example.edu',
    });
    await answerConsent(frame);
    await page.reload();
    const reloaded = await (await embedIframe(page).elementHandle())!.contentFrame();
    await expectProblem(reloaded!);
  });

  test('an AI-graded problem asks for AI consent first', async ({ page }) => {
    const frame = await openCourse(page, EMBEDS.ltiEipl, { user: newUser() });
    const ai = frame.locator('input[name="ai_processing"]');
    await expect(ai).toBeVisible({ timeout: 15_000 });
    const proceed = frame.getByRole('button', { name: 'Continue' });
    await expect(proceed).toBeDisabled();
    await ai.check();
    await proceed.click();
    await expectProblem(frame);
  });

  test('an instructor can open it too', async ({ page }) => {
    const frame = await openCourse(page, EMBEDS.ltiMcq, {
      user: newUser('teacher'),
      role: 'instructor',
    });
    await answerConsent(frame);
  });
});

test.describe('grades in the course site', () => {
  const link = EMBEDS.ltiDebugfix;

  test('the best score arrives, and stays when later work is worse', async ({ page }) => {
    const user = newUser();
    const frame = await openCourse(page, link, { user });
    await answerConsent(frame);
    await expect(frame.locator('.embed-grade')).toHaveCount(0);

    await submitCode(frame, BUGGY_SUM_TO_N, /[1-9]\d* Failing/);
    await expectGradeLine(frame, /^Your course site has your best score so far: \d{1,2}%\.$/);
    const first = await scoresOf(user);
    expect(first.received).toHaveLength(1);
    const score = first.received[0].body.scoreGiven as number;
    expect(score).toBeLessThan(100);
    await expectGradeLine(frame, `Your course site has your best score so far: ${score}%.`);
    expect(first.received[0].body).toEqual({
      userId: `sub-${user}`,
      scoreGiven: score,
      scoreMaximum: 100,
      activityProgress: 'Completed',
      gradingProgress: 'FullyGraded',
      timestamp: expect.stringMatching(/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/),
      // Canvas dates the attempt by it.
      submission: { submittedAt: expect.stringMatching(/Z$/) },
    });

    await submitCode(frame, FIXED_SUM_TO_N, '0 Failing');
    await expectGradeLine(frame, 'Your course site has your best score so far: 100%.');

    await submitCode(frame, BUGGY_SUM_TO_N, /[1-9]\d* Failing/);
    await expectGradeLine(frame, 'Your course site has your best score so far: 100%.');

    const { received, gradebook } = await scoresOf(user);
    expect(received.map(({ status, body }) => [status, body.scoreGiven])).toEqual([
      [200, score],
      [200, 100],
    ]);
    // A better score is not another attempt.
    expect(gradebook[link]).toMatchObject({ score: 100, attempts: 1 });

    // And on the next visit.
    const again = await openCourse(page, link, { user });
    await expectProblem(again);
    await expectGradeLine(again, 'Your course site has your best score so far: 100%.');
  });

  test('a course site that is down gets it later', async ({ page }) => {
    const user = newUser();
    await refuseScores(user, 503, 1);
    const frame = await openCourse(page, link, { user });
    await answerConsent(frame);
    await submitCode(frame, FIXED_SUM_TO_N, '0 Failing');
    await expectGradeLine(
      frame,
      'Your score has not reached your course site yet. It will be sent again automatically.',
    );
    // This stack runs no beat, so the next submission is what sends it: the
    // best score, though this answer is worse.
    await submitCode(frame, BUGGY_SUM_TO_N, /[1-9]\d* Failing/);
    await expectGradeLine(frame, 'Your course site has your best score so far: 100%.');
    const { received } = await scoresOf(user);
    expect(received.map(({ status, body }) => [status, body.scoreGiven])).toEqual([
      [503, 100],
      [200, 100],
    ]);
  });

  test('a course site that refuses it for good: the student is told', async ({ page }) => {
    const user = newUser();
    await refuseScores(user, 422, 1);
    const frame = await openCourse(page, link, { user });
    await answerConsent(frame);
    await submitCode(frame, FIXED_SUM_TO_N, '0 Failing');
    await expectGradeLine(
      frame,
      'Your course site did not accept your score. Your work is saved here; tell your instructor.',
    );
    expect((await scoresOf(user)).gradebook).toEqual({});
  });

  test('an instructor only previews it', async ({ page }) => {
    const user = newUser('teacher');
    const frame = await openCourse(page, link, { user, role: 'instructor' });
    await answerConsent(frame);
    await expectGradeLine(frame, 'Preview: no score is sent to your course site.');
    await submitCode(frame, FIXED_SUM_TO_N, '0 Failing');
    await expectGradeLine(frame, 'Preview: no score is sent to your course site.');
    expect((await scoresOf(user)).received).toEqual([]);
  });
});

test.describe('proof that this browser started the login', () => {
  test('the storage frame may load after the tool', async ({ page }) => {
    const frame = await openCourse(page, EMBEDS.ltiMcq, { user: newUser(), storage: 'late' });
    await answerConsent(frame);
  });

  test('without platform storage the login cookie does, where the browser allows it', async ({
    page,
  }, testInfo) => {
    const frame = await openCourse(page, EMBEDS.ltiMcq, { user: newUser(), storage: 'no' });
    if (testInfo.project.name === 'embed-firefox') {
      // Neither storage nor third-party cookies: a clear refusal, no guess.
      await expectRefused(frame);
    } else {
      await answerConsent(frame);
    }
  });

  test('a login of another browser opens nothing', async ({ page }) => {
    const frame = await openCourse(page, EMBEDS.ltiMcq, {
      user: newUser('attacker'),
      fault: 'other-browser',
    });
    await expectRefused(frame);
  });
});

test.describe('launches that open nothing', () => {
  test('a launch finished in another browser', async ({ page, browser }) => {
    // The attacker makes a whole launch in their own browser, all but the
    // last request, which would use up its one-time code.
    let code = '';
    await page.route('**/api/embed/session/', async (route) => {
      code = (route.request().postDataJSON() as { launch: string }).launch;
      await route.abort();
    });
    await openCourse(page, EMBEDS.ltiMcq, { user: newUser('attacker') });
    await expect.poll(() => code, { timeout: 15_000 }).not.toBe('');

    // The victim follows a link to where that launch had got to.
    const victim = await browser.newContext();
    const theirs = await victim.newPage();
    await theirs.goto(`${APP_ORIGIN}/embed/${EMBEDS.ltiMcq}/#lti=${code}`);
    await expectRefused(theirs.mainFrame());
    await victim.close();
  });

  const faults: Array<NonNullable<LaunchOptions['fault']>> = [
    'aud',
    'deployment',
    'expired',
    'nonce',
    'signature',
  ];
  for (const fault of faults) {
    test(`wrong ${fault}`, async ({ page }) => {
      const frame = await openCourse(page, EMBEDS.ltiMcq, { user: newUser(), fault });
      await expectRefused(frame);
    });
  }

  test('a launch sent a second time', async ({ page }) => {
    const user = newUser();
    await answerConsent(await openCourse(page, EMBEDS.ltiMcq, { user }));
    await expectRefused(await openCourse(page, EMBEDS.ltiMcq, { user, fault: 'replay' }));
  });

  test('a forged state: not even the message may be framed', async ({ page }) => {
    // Nobody vouches for whose page this is. The frame showed the platform's
    // page before, and Firefox goes on reporting that address for it, so
    // expectFrameBlocked cannot tell: the refused page's script never loads.
    const scripts: string[] = [];
    page.on('request', (request) => {
      if (request.url().includes('embed-main')) {
        scripts.push(request.url());
      }
    });
    const answer = page.waitForResponse((response) => response.url().includes('/embed/lti/launch/'));
    await openCourse(page, EMBEDS.ltiMcq, { user: newUser(), fault: 'state' });
    const refusal = await answer;
    expect(refusal.status()).toBe(403);
    expect(await refusal.headerValue('content-security-policy')).toContain("frame-ancestors 'none'");
    await page.waitForTimeout(1_000);
    expect(scripts).toEqual([]);
  });

  test('an embed the platform has no share in', async ({ page }) => {
    const frame = await openCourse(page, EMBEDS.mcq, { user: newUser() });
    await expect(frame.getByRole('alert')).toHaveText('This problem is not available.', {
      timeout: 15_000,
    });
  });

  test('the address itself, without a launch', async ({ page }) => {
    const frame = await openCourse(page, EMBEDS.ltiMcq, { user: newUser(), direct: true });
    await expect(frame.getByRole('alert')).toHaveText(
      'Open this problem from its page on your course site.',
      { timeout: 15_000 },
    );
  });

  test('a page of another site cannot frame it', async ({ page }) => {
    await expectFrameBlocked(await openHost(page, 'demo', EMBEDS.ltiMcq));
  });
});
