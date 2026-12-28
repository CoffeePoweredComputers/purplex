/**
 * E2E Tests -- comprehension levels of the types that are graded on them
 *
 * What the author sets must still be there after a reload (#323), the switch
 * must show what the server grades on, and an unchanged save must not turn the
 * levels off (#328).
 *
 * Run: npx playwright test e2e/instructor/comprehension-levels.spec.ts
 */

import { test, expect, type Page } from '@playwright/test';
import { apiAs } from '../helpers/api';
import { openTab, waitForPanel } from '../helpers/authoring';
import { uniqueTitle } from '../helpers/instructor';
import { navigateAs } from '../helpers/navigation';

const LEVELS = [
  'segmentation_enabled',
  'segmentation_config',
  'segmentation_threshold',
  'requires_highlevel_comprehension',
];

const levelsOf = (problem: Record<string, unknown>) =>
  Object.fromEntries(LEVELS.map((field) => [field, problem[field]]));

async function save(page: Page, url: string) {
  const saved = page.waitForResponse(
    (response) => response.request().method() === 'PUT' && response.url().endsWith(url),
  );
  await page.getByRole('button', { name: /save/i }).click();
  expect((await saved).status()).toBe(200);
}

for (const role of ['admin', 'instructor'] as const) {
  for (const problemType of ['eipl', 'probeable_spec']) {
    test(`${role}: ${problemType} keeps its comprehension levels`, async ({ page }) => {
      await navigateAs(page, role, `/${role}/problems`);
      const created = await apiAs(page, role, 'POST', `/api/${role}/problems/`, {
        problem_type: problemType,
        title: uniqueTitle(`Levels ${role} ${problemType}`),
        description: 'Squares a number.',
        function_name: 'square',
        function_signature: 'def square(x: int) -> int',
        reference_solution: 'def square(x):\n    return x * x',
        test_cases: [{ inputs: [2], expected_output: 4 }],
      });
      expect(created.status).toBe(201);
      const url = `/api/${role}/problems/${created.data.slug}/`;
      // EiPL is written in the authoring panel, the other type in its own form
      const isPanel = problemType === 'eipl';
      const toggle = isPanel
        ? page.getByRole('checkbox', { name: 'Classify explanations by level' })
        : page.getByRole('checkbox', { name: /segmentation/i });
      const threshold = page.locator(isPanel ? '#levels_threshold' : '.threshold-input');
      const segment = isPanel
        ? page.getByTestId('levels-high').getByRole('textbox', { name: 'Text of segment 1' })
        : page.locator('.example-block.relational .segment-input');
      const addSegment = isPanel
        ? page.getByTestId('levels-high-add')
        : page.locator('.example-block.relational .btn-sm');
      const showLevels = async () => {
        if (isPanel) {
          await waitForPanel(page);
          await openTab(page, 'levels');
        }
      };

      try {
        // Never set, so graded by the type's default: on
        expect(created.data.segmentation_enabled).toBe(true);
        await page.goto(`/${role}/problems/${created.data.slug}/edit`);
        await showLevels();
        await expect(toggle).toBeChecked({ timeout: 15000 });
        await save(page, url);
        const unchanged = await apiAs(page, role, 'GET', url);
        expect(levelsOf(unchanged.data)).toEqual(levelsOf(created.data));

        await threshold.fill('4');
        await addSegment.click();
        await segment.fill('squares the input');
        await save(page, url);

        await page.reload();
        await showLevels();
        await expect(toggle).toBeChecked({ timeout: 15000 });
        await expect(threshold).toHaveValue('4');
        await expect(segment).toHaveValue('squares the input');

        await toggle.uncheck();
        await save(page, url);
        await page.reload();
        await expect(page.locator('#title')).toHaveValue(/Levels/, { timeout: 15000 });
        await showLevels();
        await expect(toggle).not.toBeChecked();
        expect((await apiAs(page, role, 'GET', url)).data.segmentation_enabled).toBe(false);
      } finally {
        await apiAs(page, role, 'DELETE', url);
      }
    });
  }
}
