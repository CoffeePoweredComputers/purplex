/**
 * E2E Tests -- opening the problem editor loads the categories without an error
 *
 * An instructor used to get a 403 from the admin endpoint and an unhandled
 * error in the console (#324).
 *
 * Run: npx playwright test e2e/instructor/editor-categories.spec.ts
 */

import { test, expect } from '@playwright/test';
import { navigateAs } from '../helpers/navigation';

const PAGES = { new: 'new', existing: 'e2e-debugfix-1/edit' };

for (const role of ['admin', 'instructor'] as const) {
  for (const [name, path] of Object.entries(PAGES)) {
    test(`${role}: the editor of a ${name} problem loads the categories`, async ({ page }) => {
      const unhandled: string[] = [];
      page.on('pageerror', (error) => unhandled.push(error.message));
      page.on('console', (message) => {
        if (message.text().includes('Unhandled Vue error')) {unhandled.push(message.text());}
      });
      const refused: string[] = [];
      page.on('response', (response) => {
        if (response.status() === 403) {refused.push(response.url());}
      });
      const categories = page.waitForResponse(
        (response) => response.url().includes('/categories/'),
        { timeout: 15000 },
      );

      await navigateAs(page, role, `/${role}/problems/${path}`);
      expect((await categories).status()).toBe(200);
      await expect(page.locator('#problem_type')).toHaveValue(
        name === 'new' ? 'eipl' : 'debug_fix',
        { timeout: 15000 },
      );

      expect(refused).toEqual([]);
      expect(unhandled).toEqual([]);
    });
  }
}
