import { expect, Frame } from '@playwright/test';
import { setAceEditorValue } from '../helpers/ace-editor';
import { codeFeedback } from '../helpers/selectors';

/**
 * What a visitor does and sees inside an LTI embed, whichever platform opened
 * it: the mock (lti.spec.ts) or a real Canvas (e2e/canvas/).
 */

const GRADING_TIMEOUT = 60_000;

/** Answers to e2e-debugfix-1, which has a visible test (5) and a hidden one
 *  (1): right in both, in neither, and in the hidden one only. The bar with
 *  passing and failing tests counts the visible one. */
export const FIXED_SUM_TO_N = [
  'def sum_to_n(n):',
  '    total = 0',
  '    for i in range(1, n + 1):',
  '        total += i',
  '    return total',
].join('\n');
export const BUGGY_SUM_TO_N = FIXED_SUM_TO_N.replace('n + 1', 'n');
export const HALF_RIGHT_SUM_TO_N = 'def sum_to_n(n):\n    return n';

export async function expectProblem(frame: Frame): Promise<void> {
  await expect(frame.locator('.embed-problem')).toBeVisible({ timeout: 15_000 });
}

/** The research question is asked (and refused); the problem then shows. */
export async function answerConsent(frame: Frame): Promise<void> {
  await expect(frame.locator('input[name="research_use"]')).toBeVisible({ timeout: 15_000 });
  await frame.getByRole('button', { name: 'Continue' }).click();
  await expectProblem(frame);
}

/** Submit a Debug-fix answer; `failing`: how many tests it must fail. */
export async function submitCode(
  frame: Frame,
  code: string,
  failing: string | RegExp,
): Promise<void> {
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
export async function expectGradeLine(frame: Frame, text: string | RegExp): Promise<void> {
  await expect(frame.locator('.embed-grade')).toHaveText(text, { timeout: 15_000 });
}

/** The launch was refused: the page says so, and there is no problem. */
export async function expectRefused(frame: Frame): Promise<void> {
  await expect(frame.getByRole('alert')).toHaveText(
    'This page could not confirm who you are. Reload the page to try again.',
    { timeout: 15_000 },
  );
  await expect(frame.locator('.embed-problem')).toHaveCount(0);
}
