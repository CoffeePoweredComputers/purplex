/**
 * E2E: the hint menu and the code agree on which hints are on (#127).
 *
 * The hint endpoints are intercepted, so every hint is unlocked without
 * submissions and one test can serve a hint that cannot be applied.
 *
 * Seeded data: problem set e2e-basics, e2e-eipl-1 (p=1) next to e2e-mcq-1
 * (p=0), both reached with the navigation arrows.
 */

import { test, expect, Page } from '@playwright/test';
import { navigateAs } from '../helpers/navigation';

const EIPL_URL = '/courses/CS101-2024/problem-set/e2e-basics?p=1';

const SUBGOALS = {
  subgoals: [{ line_start: 2, line_end: 2, title: 'Start', explanation: 'Set up the total' }],
};

async function serveHints(page: Page, content: Record<string, unknown>): Promise<void> {
  await page.route(/\/api\/problems\/e2e-eipl-1\/hints\//, async (route) => {
    const type = new URL(route.request().url()).pathname.split('/hints/')[1].replace('/', '');
    await route.fulfill({
      json: type
        ? { type, content: content[type], min_attempts: 0 }
        : {
            available_hints: Object.keys(content).map((hint) => ({
              type: hint,
              title: hint,
              description: '',
              unlocked: true,
            })),
            hints_used: [],
          },
    });
  });
}

async function openHintMenu(page: Page): Promise<void> {
  await page.locator('.hint-button').click();
  await expect(page.locator('.hint-menu')).toBeVisible();
}

const toggle = (page: Page, type: string) => page.locator(`#hint-toggle-${type}`);
const code = (page: Page) => page.locator('#code-editor .ace_content');

test.describe('Hint menu and code stay in step', () => {
  test('a hint that is still on after leaving the problem and returning can be turned off', async ({
    page,
  }) => {
    await serveHints(page, { subgoal_highlight: SUBGOALS });
    await navigateAs(page, 'student', EIPL_URL);
    await openHintMenu(page);
    await toggle(page, 'subgoal_highlight').dispatchEvent('click');
    await expect(code(page)).toContainText('STEP 1: Set up the total');

    await page.locator('.hint-menu .close-btn').click();
    await page.getByRole('button', { name: 'Next problem', exact: true }).click();
    await expect(page).toHaveURL(/p=0/);
    await expect(code(page)).not.toContainText('STEP 1');
    await page.getByRole('button', { name: 'Previous problem', exact: true }).click();
    await expect(page).toHaveURL(/p=1/);
    await expect(code(page)).toContainText('STEP 1: Set up the total');

    await openHintMenu(page);
    await expect(toggle(page, 'subgoal_highlight')).toBeChecked();
    await toggle(page, 'subgoal_highlight').dispatchEvent('click');
    await expect(toggle(page, 'subgoal_highlight')).not.toBeChecked();
    await expect(code(page)).not.toContainText('STEP 1');
  });

  test('a hint that cannot be applied tells the student and stays off', async ({ page }) => {
    await serveHints(page, { variable_fade: {} });
    await navigateAs(page, 'student', EIPL_URL);
    await openHintMenu(page);
    await toggle(page, 'variable_fade').dispatchEvent('click');

    await expect(page.locator('.notification.error')).toContainText('Hint not applied');
    await expect(toggle(page, 'variable_fade')).not.toBeChecked();
    await expect(page.locator('.hint-item.active')).toHaveCount(0);
  });
});
