/**
 * E2E: the anonymous demo embed on a foreign site (host profile "demo").
 *
 * The host page (e2e/embed/host/demo.html, http://127.0.0.1:9000) frames
 * http://localhost:5173/embed/<public_id>/ and loads embed.js, so the embed
 * runs as a third-party iframe. It authenticates with its embed token only
 * (Authorization: Embed ...): the Firefox project blocks third-party cookies
 * to prove no cookie is needed.
 *
 * Prerequisites (as in .github/workflows/e2e.yml, embed matrix entry):
 *   1. Django on :8000 with DEMO_EMBED_ENABLED=true, CELERY_EAGER=true,
 *      DOCKER_POOL_ENABLED=false, USE_MOCK_OPENAI=true and
 *      DEMO_SUBMISSIONS_PER_VISITOR=2 (the tiny cap the cap test runs into;
 *      the per-IP and hourly caps raised, every test is from 127.0.0.1)
 *   2. Vite dev server on :5173
 *   3. The host server on 127.0.0.1:9000 (see host.ts)
 *   4. create_test_users, seed_e2e_data, then seed_e2e_embeds (which also
 *      resets the demo counters, so every run starts with fresh caps)
 *
 * Every test opens a new browser context, so every test is a new visitor
 * with its own token and its own per-visitor cap.
 */

import { test, expect, Frame, Page } from '@playwright/test';
import { setAceEditorValue } from '../helpers/ace-editor';
import { holdProbeHistory } from '../helpers/probe';
import { codeFeedback } from '../helpers/selectors';
import {
  APP_ORIGIN,
  DEFAULT_FRAME_HEIGHT,
  EMBEDS,
  frameIsBlocked,
  HOST_ORIGIN,
  hostRecord,
  iframeHeight,
  openHost,
  startEmbed,
  waitForScore,
} from './host';

/** DEMO_SUBMISSIONS_PER_VISITOR in the E2E environment. */
const VISITOR_CAP = 2;

const GRADING_TIMEOUT = 60_000;

const FIXED_SUM_TO_N = [
  'def sum_to_n(n):',
  '    total = 0',
  '    for i in range(1, n + 1):',
  '        total += i',
  '    return total',
].join('\n');

const FIXED_SUM_ARRAY = [
  'int sumArray(const int* nums, int nums_len) {',
  '    int total = 0;',
  '    for (int i = 0; i < nums_len; i++) {',
  '        total += nums[i];',
  '    }',
  '    return total;',
  '}',
].join('\n');

const SORTED = 'def mystery(lst):\n    return sorted(lst)';

/** Put code in the problem's code editor and press Submit. */
async function submitCode(frame: Frame, code: string): Promise<void> {
  await setAceEditorValue(frame, '#codeEditor', code);
  const submit = frame.locator('#submitButton');
  await expect(submit).toBeEnabled();
  await submit.click();
}

/** Type an explanation into the EiPL editor (keyboard input reaches the frame). */
async function typeExplanation(page: Page, frame: Frame, text: string): Promise<void> {
  await frame.locator('#promptEditor .ace_text-input').first().focus();
  await page.keyboard.type(text, { delay: 5 });
}

/** Probe with `args` and wait for the shown result (a first probe compiles). */
async function probeWith(frame: Frame, args: string, result: string): Promise<void> {
  const line = frame.locator('#probe-args');
  await line.fill(args);
  await expect(line).toHaveJSProperty('textContent', args);
  await frame.locator('button.probe-btn').click();
  await expect(frame.locator('.probe-panel .fn-result')).toHaveText(result, { timeout: 20_000 });
}

/** The score event is in 0..1 and the embed's message stream reached the host. */
async function expectScoreInRange(page: Page, count = 1): Promise<number> {
  const { score } = await waitForScore(page, count, GRADING_TIMEOUT);
  expect(typeof score).toBe('number');
  expect(score).toBeGreaterThanOrEqual(0);
  expect(score).toBeLessThanOrEqual(1);
  return score;
}

test.describe('Demo embed on a foreign host', () => {
  test('loads cross-site and keeps one fixed height from the notice to the results', async ({
    page,
  }) => {
    const frame = await openHost(page, 'demo', EMBEDS.debugfix);

    // Two different sites: the host page and the framed Purplex page.
    expect(new URL(page.url()).origin).toBe(HOST_ORIGIN);
    expect(new URL(frame.url()).origin).toBe(APP_ORIGIN);
    expect(frame.parentFrame()).toBe(page.mainFrame());

    // The notice asks once for the fixed height (lti.frameResize) and
    // embed.js applies it.
    await expect(frame.getByRole('heading', { name: 'Before you start' })).toBeVisible();
    await expect.poll(() => iframeHeight(page)).toBe(DEFAULT_FRAME_HEIGHT);
    const below = page.locator('#below');
    const belowTop = await below.evaluate((el) => el.getBoundingClientRect().top);

    await startEmbed(frame);
    expect(await iframeHeight(page)).toBe(DEFAULT_FRAME_HEIGHT);
    // Results are in place from the start, beside the problem.
    await expect(frame.locator('.embed-pane--results')).toContainText('Results appear here.');
    await expect(frame.getByRole('tab')).toHaveCount(0);

    await submitCode(frame, FIXED_SUM_TO_N);
    expect(await iframeHeight(page)).toBe(DEFAULT_FRAME_HEIGHT);
    expect(await expectScoreInRange(page)).toBe(1);
    await expect(frame.locator(codeFeedback.summaryBar)).toBeVisible();

    // Nothing on the host page moved, the frame was never resized again, and
    // the page in the frame does not scroll (its panes do).
    expect(await iframeHeight(page)).toBe(DEFAULT_FRAME_HEIGHT);
    expect(await below.evaluate((el) => el.getBoundingClientRect().top)).toBe(belowTop);
    const subjects = (await hostRecord(page)).subjects;
    expect(subjects.filter((s) => s === 'lti.frameResize')).toHaveLength(1);
    expect(subjects).toContain('SPLICE.sendEvent');
    expect(
      await frame.evaluate(() => {
        const doc = document.scrollingElement as HTMLElement;
        return doc.scrollHeight <= window.innerHeight && doc.scrollWidth <= window.innerWidth;
      }),
    ).toBe(true);
    // The results are inside the frame, not below its fold.
    expect(
      await frame
        .locator('.embed-pane--results')
        .evaluate((el) => el.getBoundingClientRect().bottom <= window.innerHeight),
    ).toBe(true);
  });

  test('EiPL: submit an explanation, see feedback, host gets a 0..1 score', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.eipl);
    await startEmbed(frame);

    await typeExplanation(
      page,
      frame,
      'It adds up every number in the list and returns the total sum.',
    );
    const submit = frame.locator('#submitButton');
    await expect(submit).toBeEnabled();
    await submit.click();

    await expectScoreInRange(page);
    await expect(frame.locator('.feedback-container')).toBeVisible();
    await expect(frame.locator('.generating-feedback-panel')).toHaveCount(0);
    await expect(frame.getByText('CORRECTNESS')).toBeVisible();
    // No embed error message (the feedback has alerts of its own).
    await expect(frame.locator('.embed-message')).toHaveCount(0);
  });

  test('Debug-fix (Python): the fixed code passes every test, score 1', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.debugfix);
    await startEmbed(frame);

    await submitCode(frame, FIXED_SUM_TO_N);

    expect(await expectScoreInRange(page)).toBe(1);
    await expect(frame.locator(codeFeedback.summaryBar)).toBeVisible();
    await expect(frame.locator(codeFeedback.failingCount)).toHaveText(/\b0 Failing/);
  });

  test('Debug-fix (C): the fixed code passes every test, score 1', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.cDebugfix);
    await startEmbed(frame);

    await submitCode(frame, FIXED_SUM_ARRAY);

    expect(await expectScoreInRange(page)).toBe(1);
    await expect(frame.locator(codeFeedback.summaryBar)).toBeVisible();
    await expect(frame.locator(codeFeedback.failingCount)).toHaveText(/\b0 Failing/);
  });

  test('Debug-fix (C): a renamed function fails every test and says why', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.cDebugfix);
    await startEmbed(frame);

    // Refused before it compiles: the whole answer fails, not one test.
    await submitCode(frame, FIXED_SUM_ARRAY.replace('sumArray', 'sumAll'));

    expect(await expectScoreInRange(page)).toBe(0);
    await expect(frame.locator(codeFeedback.failingCount)).not.toHaveText(/\b0 Failing/);
    await expect(frame.locator(`${codeFeedback.failingTest} .actual.is-error`).first()).toHaveText(
      'Code does not define the function sumArray',
    );
  });

  test('Probeable Code: probe the oracle, then submit code', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.probeable);
    await startEmbed(frame);

    const args = frame.locator('#probe-args');
    await args.fill('[3, 1, 2]');
    await expect(args).toHaveJSProperty('textContent', '[3, 1, 2]');
    await frame.locator('button.probe-btn').click();
    await expect(frame.locator('.probe-panel .fn-result')).toHaveText('[1,2,3]');

    await submitCode(frame, SORTED);

    expect(await expectScoreInRange(page)).toBe(1);
    await expect(frame.locator(codeFeedback.ladder)).toBeVisible();
    await expect(frame.locator(codeFeedback.pipFail)).toHaveCount(0);
  });

  test('Probeable Spec: probe the oracle, then explain it', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.probeableSpec);
    await startEmbed(frame);

    await probeWith(frame, '4', '16');
    await typeExplanation(page, frame, 'It multiplies the number by itself and returns the square.');
    const submit = frame.locator('#submitButton');
    await expect(submit).toBeEnabled();
    await submit.click();

    // The seeded problem has no tests: nothing to pass, so only that a graded
    // result comes back.
    await expectScoreInRange(page);
    await expect(frame.locator('.embed-message')).toHaveCount(0);
  });

  test('Probeable Code: a timed refill counts down and comes back by itself', async ({ page }) => {
    await page.clock.install();
    const frame = await openHost(page, 'demo', EMBEDS.probeableRefill);
    await startEmbed(frame);
    const rule = frame.locator('.probe-panel .probe-rule');
    const line = frame.locator('#probe-args');
    await expect(rule).toHaveText('1 question; it comes back after 10 s');

    await probeWith(frame, '1, 4', '5');
    await expect(rule).toHaveText(/\(next in 0:(10|0\d)\)$/);
    await expect(line).toHaveAttribute('contenteditable', 'false');

    await page.clock.fastForward(10_000);
    await expect(rule).toHaveText('1 question; it comes back after 10 s');
    await expect(line).not.toHaveAttribute('contenteditable', 'false');
  });

  test('Probeable Code: a late default question stays out of a box in use (#330)', async ({
    page,
  }) => {
    const release = await holdProbeHistory(page);
    const frame = await openHost(page, 'demo', EMBEDS.probeableRefill);
    await startEmbed(frame);
    const line = frame.locator('#probe-args');
    await line.click();

    await release();
    await page.keyboard.type('1, 4');
    await expect(line).toHaveJSProperty('textContent', '1, 4');
  });

  test('Probeable Code: the ask-first reminder asks once, then submits', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.probeableReminder);
    await startEmbed(frame);

    await submitCode(frame, 'def add(a, b):\n    return a + b');
    const dialog = frame.getByRole('alertdialog');
    await expect(dialog).toContainText('You have not asked the client anything');
    await dialog.getByRole('button', { name: 'Submit anyway' }).click();

    await expect(dialog).toHaveCount(0);
    expect(await expectScoreInRange(page)).toBe(1);
  });

  test('Probeable Code (Java): probe the oracle, then submit code', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.javaProbeable);
    await startEmbed(frame);

    await probeWith(frame, '"ab", 3', '"ababab"');
    await submitCode(
      frame,
      [
        'public static String repeatWord(String word, int times) {',
        '    return word.repeat(Math.max(0, times));',
        '}',
      ].join('\n'),
    );

    expect(await expectScoreInRange(page)).toBe(1);
    await expect(frame.locator(codeFeedback.pipPass)).toHaveCount(2);
    await expect(frame.locator(codeFeedback.hiddenLine)).toHaveText('1 of 1 hidden test passed');
    await expect(frame.locator(codeFeedback.pipFail)).toHaveCount(0);
  });

  for (const { language, embed, param, input, call, result } of [
    {
      language: 'Python',
      embed: EMBEDS.refute,
      param: 'x',
      input: '-5',
      call: 'f(x=-5)',
      result: '-10',
    },
    {
      language: 'C',
      embed: EMBEDS.cRefute,
      param: 'nums',
      input: '{5, 2}',
      call: 'lastOf({5, 2})',
      result: '2',
    },
  ]) {
    test(`Refute (${language}): try a counterexample, submit it, score 1`, async ({ page }) => {
      const frame = await openHost(page, 'demo', embed);
      await startEmbed(frame);

      await frame.locator(`#param-${param}`).fill(input);
      await frame.locator('.refute-input .test-btn').click();
      const attempt = frame.locator('.refute-input .attempt-row');
      await expect(attempt.locator('.attempt-call')).toHaveText(call, { timeout: 20_000 });
      await expect(attempt.locator('.attempt-result')).toHaveText(result);
      await expect(attempt.locator('.badge-success')).toBeVisible();

      await frame.locator('.refute-input .submit-button').click();
      expect(await expectScoreInRange(page)).toBe(1);
      const feedback = frame.locator('.refute-feedback');
      await expect(feedback.locator('.result-banner--success')).toBeVisible();
      await expect(feedback.locator('.output-display code')).toHaveText(result);
    });
  }

  test('the per-visitor cap shows "Demo limit reached for today."', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.debugfix);
    await startEmbed(frame);

    for (let n = 1; n <= VISITOR_CAP; n++) {
      await submitCode(frame, FIXED_SUM_TO_N);
      await expectScoreInRange(page, n);
      await expect(frame.locator('#submitButton')).toBeEnabled();
    }

    await submitCode(frame, FIXED_SUM_TO_N);
    await expect(frame.locator('.embed-message')).toHaveText('Demo limit reached for today.');
    expect((await hostRecord(page)).scores).toHaveLength(VISITOR_CAP);
  });
});

test.describe('Embeds that must not work', () => {
  for (const [label, publicId] of [
    ['an inactive embed', EMBEDS.inactive],
    ['an unknown embed id', 'e2e-no-such-embed'],
  ] as const) {
    test(`${label} shows nothing usable`, async ({ page, request }) => {
      const response = await request.get(`${APP_ORIGIN}/embed/${publicId}/`);
      expect(response.status()).toBe(404);

      // The browser refuses the 404 page (it may not be framed). A refused
      // frame is never scripted (see frameIsBlocked); a document that did
      // load must offer nothing to use.
      const frame = await openHost(page, 'demo', publicId);
      if (!frameIsBlocked(frame)) {
        await expect(frame.getByRole('button', { name: 'Start' })).toHaveCount(0);
        await expect(frame.locator('#embed-app')).toHaveCount(0);
        await expect(frame.locator('#submitButton')).toHaveCount(0);
      }

      // Nor does the session API start a visit for it.
      const session = await request.post(`${APP_ORIGIN}/api/embed/session/`, {
        data: { public_id: publicId },
      });
      expect(session.status()).toBe(404);
    });
  }
});

test.describe('Embed layout on the host page', () => {
  test('a narrow frame shows Problem and Results tabs and opens Results when graded', async ({
    page,
  }) => {
    const frame = await openHost(page, 'demo', EMBEDS.debugfix, { frameWidth: 360 });
    await startEmbed(frame);

    const problemTab = frame.getByRole('tab', { name: 'Problem' });
    const resultsTab = frame.getByRole('tab', { name: 'Results' });
    await expect(problemTab).toHaveAttribute('aria-selected', 'true');
    await expect(frame.locator('#embed-pane-results')).toBeHidden();

    // The results tab is there before any submission, empty.
    await resultsTab.click();
    await expect(frame.locator('#embed-pane-results')).toContainText('Results appear here.');
    await problemTab.click();

    await submitCode(frame, FIXED_SUM_TO_N);
    expect(await expectScoreInRange(page)).toBe(1);
    await expect(resultsTab).toHaveAttribute('aria-selected', 'true');
    await expect(frame.locator('#embed-pane-problem')).toBeHidden();
    await expect(frame.locator(codeFeedback.summaryBar)).toBeVisible();

    expect(await iframeHeight(page)).toBe(DEFAULT_FRAME_HEIGHT);
    expect(
      await frame.evaluate(() => {
        const doc = document.scrollingElement as HTMLElement;
        return doc.scrollWidth <= window.innerWidth;
      }),
    ).toBe(true);
  });

  test('results taller than the frame scroll inside the Results pane', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.cDebugfix, { frameWidth: 360 });
    await startEmbed(frame);

    // A compile error fails every test with the compiler's output: far
    // more than one frame of results.
    await submitCode(frame, 'int sumArray(const int* nums, int nums_len) {\n    return nums_len +;\n}');
    await expectScoreInRange(page);
    const pane = frame.locator('#embed-pane-results');
    await expect(pane).toBeVisible();
    await expect(frame.locator(codeFeedback.summaryBar)).toBeVisible();

    // The pane scrolls, and scrolled to its end it shows the end of the
    // feedback: nothing is cut off out of reach.
    const reach = await pane.evaluate((el) => {
      el.scrollTop = el.scrollHeight;
      const feedback = el.firstElementChild as HTMLElement;
      return {
        scrolls: el.scrollHeight > el.clientHeight,
        hiddenBelow: feedback.getBoundingClientRect().bottom - el.getBoundingClientRect().bottom,
      };
    });
    expect(reach.scrolls).toBe(true);
    expect(reach.hiddenBelow).toBeLessThanOrEqual(1);
    expect(await iframeHeight(page)).toBe(DEFAULT_FRAME_HEIGHT);
  });

  for (const [query, system, expected] of [
    ['theme=light', 'dark', 'light'],
    ['theme=dark', 'light', 'dark'],
    ['', 'light', 'light'],
    ['', 'dark', 'dark'],
  ] as const) {
    test(`${query || 'no theme'} on a ${system} system is ${expected}`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: system });
      const frame = await openHost(page, 'demo', EMBEDS.debugfix, { query });
      const theme = frame.locator('html');
      await expect(theme).toHaveAttribute('data-theme', expected);

      // Still so once the problem (and its code editor) is on screen.
      await startEmbed(frame);
      await expect(theme).toHaveAttribute('data-theme', expected);
      const aceTheme = expected === 'light' ? 'ace-tomorrow' : 'ace-tomorrow-night-eighties';
      await expect(frame.locator('#codeEditor .ace_editor')).toHaveClass(new RegExp(`(^|\\s)${aceTheme}(\\s|$)`));
    });
  }

  for (const theme of ['light', 'dark'] as const) {
    test(`no gray text in the ${theme} theme: hints and labels use the primary text colour`, async ({
      page,
    }) => {
      const frame = await openHost(page, 'demo', EMBEDS.debugfix, { query: `theme=${theme}` });
      await startEmbed(frame);

      // The gray tokens resolve to the primary text colour on this page,
      // including in <body> itself, where the modals are teleported. Hint
      // descriptions, "Unlocks when ...", "View version:" and "Size" use
      // them.
      const colours = await frame.evaluate(() => {
        const probe = (token: string) => {
          const el = document.createElement('span');
          el.style.color = `var(${token})`;
          document.body.appendChild(el);
          const colour = getComputedStyle(el).color;
          el.remove();
          return colour;
        };
        return {
          primary: probe('--color-text-primary'),
          secondary: probe('--color-text-secondary'),
          tertiary: probe('--color-text-tertiary'),
          muted: probe('--color-text-muted'),
        };
      });
      expect(colours.secondary).toBe(colours.primary);
      expect(colours.tertiary).toBe(colours.primary);
      expect(colours.muted).toBe(colours.primary);

      // "Press Escape to leave the editor", under the code editor.
      const hint = frame.locator('.editor-escape-hint').first();
      await expect(hint).toBeVisible();
      await expect(hint).toHaveCSS('color', colours.primary);
    });
  }

  test('a locked feedback card keeps its text at full strength', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.eipl);
    await startEmbed(frame);
    await typeExplanation(page, frame, 'It adds up every number in the list and returns the total.');
    await frame.locator('#submitButton').click();
    await expectScoreInRange(page);

    // The mock LLM passes every version, so the abstraction card is never
    // locked here: lock the rendered card (its scoped styles apply) to see
    // what a student whose versions fail would see.
    const card = frame.locator('.abstraction-card .metric-card');
    await expect(card).toBeVisible();
    // Read the opacity the card settles on, past any transition.
    const opacity = await card.evaluate((el) => {
      el.classList.add('status-locked');
      getComputedStyle(el).opacity;
      el.getAnimations().forEach((animation) => animation.finish());
      return getComputedStyle(el).opacity;
    });
    expect(opacity).toBe('1');
  });

  test('a height the host sets on the iframe is kept, and the embed fills it', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.debugfix, { frameHeight: 420 });
    await expect.poll(async () => (await hostRecord(page)).subjects).toContain('lti.frameResize');
    expect(await iframeHeight(page)).toBe(420);

    await startEmbed(frame);
    expect(await iframeHeight(page)).toBe(420);
    const app = await frame.locator('.embed-app').boundingBox();
    expect(Math.round(app!.height)).toBe(420);
  });

  test('?height= in the embed address sets the frame height', async ({ page }) => {
    await openHost(page, 'demo', EMBEDS.debugfix, { query: 'height=700' });
    await expect.poll(() => iframeHeight(page)).toBe(700);
  });
});
