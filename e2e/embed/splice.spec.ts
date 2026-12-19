/**
 * E2E: a SPLICE-mode embed on a SPLICE consumer (host profile "splice-mock")
 * and the local stand-in for the SPLICE catalog's iframe check.
 *
 * splice-mock (e2e/embed/host/splice-mock.html) answers SPLICE.getState with
 * the state it stored from the last SPLICE.reportScoreAndState, so a reload
 * of the host page must bring the visitor's answer back. Prerequisites are
 * those of demo.spec.ts; seed_e2e_embeds creates the SPLICE embeds.
 *
 * Every test opens a new browser context: a new visitor, and a host page
 * with empty storage.
 */

import { test, expect } from '@playwright/test';
import { getAceEditorValue, setAceEditorValue } from '../helpers/ace-editor';
import {
  APP_ORIGIN,
  EMBEDS,
  HOST_ORIGIN,
  hostRecord,
  openHost,
  startEmbed,
  waitForScore,
} from './host';

const GRADING_TIMEOUT = 60_000;

const FIXED_SUM_TO_N = [
  'def sum_to_n(n):',
  '    total = 0',
  '    for i in range(1, n + 1):',
  '        total += i',
  '    return total',
].join('\n');

/** The state fields of version 1 (purplex/client/src/embed/embedState.ts). */
const STATE_V1_KEYS = ['answer', 'completion_status', 'is_correct', 'problem', 'problem_type', 'v'];

test.describe('SPLICE embed on a SPLICE consumer', () => {
  test('asks for its state at load, reports a small state, and gets the answer back on reload', async ({
    page,
  }) => {
    // Every visitor token the embed is given (works with storage blocked too).
    const tokens: string[] = [];
    page.on('response', async (response) => {
      if (response.url().endsWith('/api/embed/session/') && response.status() === 201) {
        tokens.push(((await response.json()) as { token: string }).token);
      }
    });
    let frame = await openHost(page, 'splice-mock', EMBEDS.spliceDebugfix);

    // getState goes out at load, before Start, and the host answered it
    // (no stored state yet).
    await expect.poll(async () => (await hostRecord(page)).getStateRequests?.length).toBe(1);
    const [request] = (await hostRecord(page)).getStateRequests ?? [];
    expect(request.subject).toBe('SPLICE.getState');
    expect(typeof request.message_id).toBe('string');
    expect((await hostRecord(page)).replies?.[0]).toMatchObject({
      subject: 'SPLICE.getState.response',
      message_id: request.message_id,
      state: null,
    });

    await startEmbed(frame);
    await setAceEditorValue(frame, '#codeEditor', FIXED_SUM_TO_N);
    await frame.locator('#submitButton').click();
    const { score, state } = await waitForScore(page, 1, GRADING_TIMEOUT);
    expect(score).toBe(1);

    // The state is version 1 with the visitor's answer and the grade
    // summary, nothing else.
    expect(Object.keys(state).sort()).toEqual(STATE_V1_KEYS);
    expect(state).toMatchObject({
      v: 1,
      problem: 'e2e-debugfix-1',
      problem_type: 'debug_fix',
      is_correct: true,
      completion_status: 'complete',
      answer: FIXED_SUM_TO_N,
    });
    // No credential anywhere in what the host received.
    expect(tokens.length).toBeGreaterThan(0);
    const received = JSON.stringify((await hostRecord(page)).messages);
    for (const token of tokens) {
      expect(received).not.toContain(token);
    }
    expect(received).not.toContain('Embed ');

    // Reload the host: the embed asks again and the host replays the state.
    frame = await openHost(page, 'splice-mock', EMBEDS.spliceDebugfix);
    await expect.poll(async () => (await hostRecord(page)).replies?.length).toBe(1);
    expect((await hostRecord(page)).replies?.[0].state).toEqual(state);
    await startEmbed(frame);
    await expect.poll(() => getAceEditorValue(frame, '#codeEditor')).toBe(FIXED_SUM_TO_N);
    // Restoring reports nothing: the host's score is left alone.
    expect((await hostRecord(page)).scores).toHaveLength(0);
  });

  test('a getState reply that comes after the problem rendered is applied then', async ({
    page,
  }) => {
    // A state this host stored on an earlier visit: option b of the MCQ.
    await page.addInitScript(
      ({ origin, key, state }) => {
        if (location.origin === origin) {
          localStorage.setItem(key, JSON.stringify(state));
        }
      },
      {
        origin: HOST_ORIGIN,
        key: `splice-mock:state:${EMBEDS.spliceMcq}`,
        state: {
          v: 1,
          problem: 'e2e-mcq-1',
          problem_type: 'mcq',
          is_correct: false,
          completion_status: 'incomplete',
          answer: 'b',
        },
      },
    );
    const frame = await openHost(page, 'splice-mock', EMBEDS.spliceMcq, { hold: true });
    await expect.poll(async () => (await hostRecord(page)).getStateRequests?.length).toBe(1);

    // The page does not wait for the reply.
    await startEmbed(frame);
    const optionB = frame.locator('#option-b');
    await expect(optionB).not.toBeChecked();

    await page.evaluate(() => (window as unknown as { __releaseGetState: () => void }).__releaseGetState());
    await expect(optionB).toBeChecked();
    expect((await hostRecord(page)).scores).toHaveLength(0);
  });
});

test.describe('SPLICE catalog iframe check (local stand-in)', () => {
  test('a SPLICE embed passes: a SPLICE message arrives within 8 s, untouched', async ({ page }) => {
    const target = `${APP_ORIGIN}/embed/${EMBEDS.spliceDebugfix}/`;
    await page.goto(`${HOST_ORIGIN}/splice-validator.html?iframe=${encodeURIComponent(target)}`);
    // The page fails itself after 8 s; waiting a little longer proves the
    // result is its own.
    await expect(page.locator('#status')).toHaveText(/^Passed: /, { timeout: 10_000 });
  });
});
