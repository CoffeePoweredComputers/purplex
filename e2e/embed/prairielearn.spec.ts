/**
 * E2E: a PrairieLearn embed on a PrairieLearn question page mock (host
 * profile "pl-mock"): signed launch → identified session → consent inside
 * the embed → graded submission → signed score token, verified here as the
 * pl-purplex element's grade() would.
 *
 * Prerequisites are those of demo.spec.ts plus PRAIRIELEARN_EMBED_ENABLED=true;
 * seed_e2e_embeds creates the PrairieLearn integration (origin
 * http://127.0.0.1:9000), its key and the embeds. Every test opens a new
 * browser context and signs a fresh launch (each is single-use).
 */

import { test, expect } from '@playwright/test';
import { setAceEditorValue } from '../helpers/ace-editor';
import { EMBEDS, hostRecord, openHost, waitForScore } from './host';
import { signLaunch, verifyScore } from './plProtocol';

const GRADING_TIMEOUT = 60_000;

const FIXED_SUM_TO_N = [
  'def sum_to_n(n):',
  '    total = 0',
  '    for i in range(1, n + 1):',
  '        total += i',
  '    return total',
].join('\n');

function uniqueUid(): string {
  return `student-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.edu`;
}

test.describe('PrairieLearn embed on a PrairieLearn page', () => {
  test('signed launch, consent, graded submission and a verifiable score token', async ({
    page,
  }) => {
    const uid = uniqueUid();
    const launch = signLaunch({
      embed: EMBEDS.plDebugfix,
      uid,
      variant: '31337',
      question: 'purplex/sum-to-n',
    });
    // The launch never travels in a URL Purplex sees.
    const urlsWithLaunch: string[] = [];
    page.on('request', (request) => {
      if (request.url().includes(launch.split('.')[1])) {
        urlsWithLaunch.push(request.url());
      }
    });

    const frame = await openHost(page, 'pl-mock', EMBEDS.plDebugfix, { launch });
    await expect.poll(async () => (await hostRecord(page)).launches).toBe(1);

    // No demo notice: a consent screen. Debug-fix needs no AI, so only the
    // optional research question is asked.
    await expect(frame.getByText('recorded under your PrairieLearn account')).toBeVisible({
      timeout: 15_000,
    });
    await expect(frame.locator('input[name="ai_processing"]')).toHaveCount(0);
    await expect(frame.locator('input[name="research_use"]')).toBeVisible();
    await expect(frame.getByText('not used for research')).toHaveCount(0);
    await frame.locator('input[name="research_use"]').check();
    await frame.getByRole('button', { name: 'Continue' }).click();

    await expect(frame.locator('.embed-problem')).toBeVisible({ timeout: 15_000 });
    await setAceEditorValue(frame, '#codeEditor', FIXED_SUM_TO_N);
    await frame.locator('#submitButton').click();
    const reported = await waitForScore(page, 1, GRADING_TIMEOUT);
    expect(reported.score).toBe(1);
    expect(typeof reported.score_token).toBe('string');

    const claims = verifyScore(reported.score_token as string);
    expect(claims).toMatchObject({
      v: 1,
      kid: 'e2e-pl-key',
      embed: EMBEDS.plDebugfix,
      uid,
      variant: '31337',
      question: 'purplex/sum-to-n',
      score: 100,
    });
    expect(urlsWithLaunch).toEqual([]);

    // Nothing but the score token left the frame: no Embed credential.
    const received = JSON.stringify((await hostRecord(page)).messages);
    expect(received).not.toContain('Embed ');
  });

  test('an AI-graded problem asks for AI consent first', async ({ page }) => {
    const launch = signLaunch({ embed: EMBEDS.plEipl, uid: uniqueUid(), variant: '1' });
    const frame = await openHost(page, 'pl-mock', EMBEDS.plEipl, { launch });

    const ai = frame.locator('input[name="ai_processing"]');
    await expect(ai).toBeVisible({ timeout: 15_000 });
    const proceed = frame.getByRole('button', { name: 'Continue' });
    await expect(proceed).toBeDisabled();
    await ai.check();
    // Research left unticked: refused, and the work goes on.
    await proceed.click();
    await expect(frame.locator('.embed-problem')).toBeVisible({ timeout: 15_000 });
  });

  test('a replayed launch opens nothing', async ({ page, browser }) => {
    const launch = signLaunch({ embed: EMBEDS.plDebugfix, uid: uniqueUid(), variant: '2' });
    const first = await openHost(page, 'pl-mock', EMBEDS.plDebugfix, { launch });
    await expect(first.locator('input[name="research_use"]')).toBeVisible({ timeout: 15_000 });

    const context = await browser.newContext();
    const other = await context.newPage();
    const second = await openHost(other, 'pl-mock', EMBEDS.plDebugfix, { launch });
    await expect(second.getByRole('alert')).toHaveText(
      'This page could not confirm who you are. Reload the page to try again.',
      { timeout: 15_000 },
    );
    await context.close();
  });

  test('a tampered launch opens nothing', async ({ page }) => {
    const launch = signLaunch({ embed: EMBEDS.plDebugfix, uid: uniqueUid(), variant: '3' });
    const [prefix, body, mac] = launch.split('.');
    const claims = JSON.parse(Buffer.from(body, 'base64url').toString('utf8'));
    claims.uid = 'someone-else@example.edu';
    const forged = `${prefix}.${Buffer.from(JSON.stringify(claims)).toString('base64url')}.${mac}`;

    const frame = await openHost(page, 'pl-mock', EMBEDS.plDebugfix, { launch: forged });
    await expect(frame.getByRole('alert')).toHaveText(
      'This page could not confirm who you are. Reload the page to try again.',
      { timeout: 15_000 },
    );
  });

  test('only the integration origin may frame it', async ({ page }) => {
    const response = await page.request.get(
      `http://localhost:5173/embed/${EMBEDS.plDebugfix}/`,
    );
    expect(response.status()).toBe(200);
    expect(response.headers()['content-security-policy']).toContain(
      'frame-ancestors http://127.0.0.1:9000',
    );
    expect(response.headers()['x-frame-options']).toBeUndefined();
  });
});
