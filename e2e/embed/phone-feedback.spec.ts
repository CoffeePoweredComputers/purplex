/**
 * E2E: the generated code of an EiPL or Prompt answer in a phone-sized embed
 * (a 360px-wide frame at the default 560px height, the column of a phone).
 *
 * The generated code is in the Correctness modal (CorrectnessModal.vue),
 * which the visitor opens from the Correctness card. Every version's code
 * must show in full, and the visitor must be able to scroll (with the wheel,
 * as a user does, not by script) to the last test result.
 *
 * Prerequisites: as for demo.spec.ts (.github/workflows/e2e.yml, embed entry);
 * the Prompt problem is Java, so the sandbox image must be built.
 */

import { test, expect, Frame, Locator, Page } from '@playwright/test';
import { EMBEDS, openHost, startEmbed, waitForScore } from './host';

const GRADING_TIMEOUT = 60_000;
const FRAME_WIDTH = 360;

/** No whitespace, so lines Ace wraps onto several rows still compare. */
function squash(text: string): string {
  return text.replace(/\s+/g, '');
}

/**
 * Turn the mouse wheel over `area` until `target` is entirely in view, as a
 * visitor scrolls. Fails if it never gets there.
 */
async function wheelUntilInView(page: Page, area: Locator, target: Locator): Promise<void> {
  const box = await area.boundingBox();
  if (!box) {
    throw new Error('wheelUntilInView: the scroll area is not on screen');
  }
  await page.mouse.move(box.x + box.width / 2, box.y + box.height - 20);
  for (let i = 0; i < 20; i += 1) {
    const ratio = await target.evaluate(
      (el) =>
        new Promise<number>((resolve) => {
          const observer = new IntersectionObserver(([entry]) => {
            observer.disconnect();
            resolve(entry.intersectionRatio);
          });
          observer.observe(el);
        }),
    );
    if (ratio >= 0.99) {
      return;
    }
    await page.mouse.wheel(0, 120);
    await page.waitForTimeout(100);
  }
  await expect(target).toBeInViewport({ ratio: 1 });
}

async function submitExplanation(page: Page, frame: Frame, text: string): Promise<void> {
  await frame.locator('#promptEditor .ace_text-input').first().focus();
  await page.keyboard.type(text, { delay: 5 });
  const submit = frame.locator('#submitButton');
  await expect(submit).toBeEnabled();
  await submit.click();
  await waitForScore(page, 1, GRADING_TIMEOUT);
}

const CASES = [
  {
    name: 'EiPL',
    embed: EMBEDS.eipl,
    explanation: 'It adds up every number in the list and returns the total sum.',
  },
  {
    name: 'Prompt (Java)',
    embed: EMBEDS.javaPrompt,
    explanation: 'It adds up every number in the array and returns the total.',
  },
];

test.describe('Generated code in a phone-sized embed', () => {
  for (const { name, embed, explanation } of CASES) {
    test(`${name}: every version's code shows in full and the last test result can be scrolled to`, async ({
      page,
    }) => {
      const frame = await openHost(page, 'demo', embed, { frameWidth: FRAME_WIDTH });
      await startEmbed(frame);
      await submitExplanation(page, frame, explanation);

      // Graded: the Results tab is open; its Correctness card opens the modal.
      await expect(frame.getByRole('tab', { name: 'Results' })).toHaveAttribute(
        'aria-selected',
        'true',
      );
      await frame.locator('.metric-card').first().click();
      const modal = frame.locator('.correctness-modal');
      await expect(modal).toBeVisible();

      const pills = modal.getByRole('tab');
      const versions = await pills.count();
      expect(versions).toBeGreaterThan(0);

      for (let i = 0; i < versions; i += 1) {
        await pills.nth(i).click();
        const panel = modal.locator(`#version-panel-${i}`);
        await expect(panel).toBeVisible();

        // The code as text (the screen-reader copy), against what Ace draws:
        // Ace draws only the rows its box has room for.
        const code = (await panel.locator('pre.code-accessible').textContent()) ?? '';
        expect(code.trim()).not.toBe('');
        const codeBlock = panel.locator('.code-block');
        await wheelUntilInView(page, modal, codeBlock);
        await expect
          .poll(async () => squash(await panel.locator('.ace_text-layer').innerText()))
          .toBe(squash(code));

        // The last test result can be scrolled into full view.
        const tests = panel.locator('.test-item');
        expect(await tests.count()).toBeGreaterThan(0);
        await wheelUntilInView(page, modal, tests.last());
      }
    });
  }
});
