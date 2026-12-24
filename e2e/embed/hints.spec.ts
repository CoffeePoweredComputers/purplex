/**
 * E2E: a hint that cannot be applied to the code in the embed (#127).
 *
 * The hint endpoints are intercepted: the hint is unlocked from the start and
 * its content is malformed. Prerequisites as in demo.spec.ts.
 */

import { test, expect } from '@playwright/test';
import { EMBEDS, openHost, startEmbed } from './host';

test('a hint that cannot be applied tells the visitor and stays off', async ({ page }) => {
  await page.route(/\/api\/problems\/e2e-eipl-1\/hints\//, async (route) => {
    const isContent = route.request().url().includes('variable_fade');
    await route.fulfill({
      json: isContent
        ? { type: 'variable_fade', content: {}, min_attempts: 0 }
        : {
            available_hints: [
              { type: 'variable_fade', title: 'Variable Fade', description: '', unlocked: true },
            ],
            hints_used: [],
          },
    });
  });

  const frame = await openHost(page, 'demo', EMBEDS.eipl);
  await startEmbed(frame);
  await frame.locator('.hint-button').click();
  const toggle = frame.locator('#hint-toggle-variable_fade');
  await toggle.dispatchEvent('click');

  await expect(frame.locator('.notification.error')).toContainText('Hint not applied');
  await expect(toggle).not.toBeChecked();
});
