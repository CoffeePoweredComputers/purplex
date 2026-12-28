/**
 * E2E Tests: Instructor Refute Problem Authoring
 *
 * A Refute problem in the authoring panel: the function with the claim check
 * under it, and the Claim tab. It has no tests. Every save needs the claim as
 * a check (claim_predicate, #339); a problem stored without one still loads.
 */

import { test, expect, Page } from '@playwright/test';
import { navigateAs } from '../helpers/navigation';
import { apiAs } from '../helpers/api';
import {
  authoring,
  fillCall,
  openTab,
  save,
  saveNew,
  setCode,
  setSignature,
} from '../helpers/authoring';
import {
  goToNewProblem,
  goToEditProblem,
  fillBasicInfo,
  deleteProblem,
  verifyProblemExists,
  verifyProblemDeleted,
  cleanupProblem,
  uniqueTitle,
} from '../helpers/instructor';

const SQUARE = 'def mystery(x: int) -> int:\n    return x * x - 1\n';

/** Write a new problem about x * x - 1, except for its claim. */
async function writeSquare(page: Page, title: string) {
  await goToNewProblem(page, 'refute');
  await fillBasicInfo(page, { title, description: 'Find a counterexample' });
  await setSignature(page, { name: 'mystery', params: [['x', 'int']], returns: 'int' });
  await setCode(page, 'reference_solution', SQUARE);
  await page.getByTestId('signature-done').click();
  await openTab(page, 'claim');
}

test.describe('Refute Problem Authoring', () => {
  const createdSlugs: string[] = [];

  test.afterEach(async ({ page }) => {
    for (const slug of createdSlugs) {
      await cleanupProblem(page, slug).catch(() => {});
    }
    createdSlugs.length = 0;
  });

  async function createByApi(page: Page, fields: object = {}) {
    await navigateAs(page, 'instructor', '/instructor/problems');
    const created = await apiAs(page, 'instructor', 'POST', '/api/instructor/problems/', {
      title: uniqueTitle('E2E Refute Edit'),
      problem_type: 'refute',
      claim_text: 'mystery always returns a positive number',
      claim_predicate: 'result > 0',
      function_signature: 'def mystery(x: int) -> int:',
      reference_solution: SQUARE,
      ...fields,
    });
    expect(created.status, JSON.stringify(created.data)).toBe(201);
    createdSlugs.push(created.data.slug);
    return created.data;
  }

  test('create Refute with a claim that can be disproved', async ({ page }) => {
    await writeSquare(page, uniqueTitle('E2E Refute Create'));
    await expect(page.getByTestId('authoring-tab-tests')).toHaveCount(0);
    await page.getByTestId('authoring-field-claim_text').fill('mystery always returns a positive number');
    await page.getByTestId('authoring-field-claim_predicate').fill('result > 0');

    // The first input does not disprove it, the second does
    const result = page.getByTestId('claim-check-result');
    await fillCall(page, 'counterexample', ['3']);
    await page.getByTestId('claim-check').click();
    await expect(page.getByTestId('claim-check-returned')).toHaveText('mystery(3) returns 8', { timeout: 30_000 });
    await expect(result).toContainText('does not disprove the claim');
    await fillCall(page, 'counterexample', ['0']);
    await expect(result).toHaveText('Not checked yet with this counterexample.');
    await page.getByTestId('claim-check').click();
    await expect(page.getByTestId('claim-check-returned')).toHaveText('mystery(0) returns -1', { timeout: 30_000 });
    await expect(result).toContainText('the claim can be disproved');

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    expect(await verifyProblemExists(page, slug)).toMatchObject({
      problem_type: 'refute',
      claim_text: 'mystery always returns a positive number',
      claim_predicate: 'result > 0',
      expected_counterexample: { x: 0 },
    });
  });

  for (const [field, other, value] of [
    ['claim_text', 'claim_predicate', 'result > 0'],
    ['claim_predicate', 'claim_text', 'mystery always returns a positive number'],
  ]) {
    test(`save is blocked without ${field}`, async ({ page }) => {
      await writeSquare(page, uniqueTitle('E2E Refute Blocked'));
      await page.getByTestId(`authoring-field-${other}`).fill(value);
      const missing = page.getByTestId(`authoring-missing-${field}`);
      await expect(missing).toBeVisible();
      await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'true');

      await openTab(page, 'basics');
      await missing.click();
      await expect(page.locator(`#${field}`)).toBeFocused();
      await page.locator(`#${field}`).fill('x');
      await expect(missing).toHaveCount(0);
      await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'false');
    });
  }

  test('a problem stored without a check loads and asks for one', async ({ page }) => {
    const { slug } = await createByApi(page);
    // The API no longer stores such a problem, so the editor is given one
    await page.route(`**/api/instructor/problems/${slug}/`, async (route) => {
      if (route.request().method() !== 'GET') {
        await route.continue();
        return;
      }
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...await response.json(), claim_predicate: '' } });
    });
    await goToEditProblem(page, slug);
    await expect(page.locator(authoring.status)).toContainText('The claim as a check');
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'true');
    await page.getByTestId('authoring-missing-claim_predicate').click();
    await expect(page.getByTestId('claim-predicate-needed')).toBeVisible();
    await page.getByTestId('authoring-field-claim_predicate').fill('result >= 0');
    const { status, data } = await save(page, 'PUT');
    expect(status, JSON.stringify(data)).toBe(200);
    expect(data.claim_predicate).toBe('result >= 0');
  });

  test('edit Refute: change the claim and remove the counterexample', async ({ page }) => {
    const { slug } = await createByApi(page, { expected_counterexample: { x: 0 } });
    await goToEditProblem(page, slug);
    await openTab(page, 'claim');
    await expect(page.getByTestId('counterexample-0')).toHaveValue('0');
    await page.getByTestId('authoring-field-claim_text').fill('mystery never returns zero');
    await page.getByTestId('authoring-field-claim_predicate').fill('result != nil');
    await expect(page.getByTestId('authoring-section-claim')).toContainText('nil is not the result');
    await page.getByTestId('authoring-field-claim_predicate').fill('result != 0');
    await fillCall(page, 'counterexample', ['']);
    expect((await save(page, 'PUT')).status).toBe(200);

    expect(await verifyProblemExists(page, slug)).toMatchObject({
      claim_text: 'mystery never returns zero',
      claim_predicate: 'result != 0',
      expected_counterexample: {},
    });
  });

  test('delete Refute and verify removal', async ({ page }) => {
    const { slug } = await createByApi(page);
    await goToEditProblem(page, slug);
    await deleteProblem(page);
    await verifyProblemDeleted(page, slug);
  });
});
