/**
 * E2E Tests: Instructor Prompt Problem Authoring
 *
 * A Prompt problem in the authoring panel: what students see (a call table, a
 * terminal session or an image), its tests, and the function in a pane that
 * starts hidden.
 */

import { test, expect, Page } from '@playwright/test';
import { navigateAs } from '../helpers/navigation';
import { apiAs } from '../helpers/api';
import {
  addTest,
  authoring,
  fillShownCall,
  fitsWindow,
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

const TOTAL = 'def total(nums: list[int], k: int) -> int:\n    return sum(nums) + k\n';

/** Write a new problem about sum(nums) + k, except for what students see. */
async function writeTotal(page: Page, title: string) {
  await goToNewProblem(page, 'prompt');
  await fillBasicInfo(page, { title, description: 'Explain what you see' });
  await page.getByTestId('authoring-pane-show').click();
  await setSignature(page, { name: 'total', params: [['nums', 'list[int]'], ['k', 'int']], returns: 'int' });
  await setCode(page, 'reference_solution', TOTAL);
  await page.getByTestId('signature-done').click();
  await openTab(page, 'tests');
  await addTest(page, ['[1, 2, 3]', '1'], '7');
  await openTab(page, 'stimulus');
}

test.describe('Prompt Problem Authoring', () => {
  const createdSlugs: string[] = [];

  test.afterEach(async ({ page }) => {
    for (const slug of createdSlugs) {
      await cleanupProblem(page, slug).catch(() => {});
    }
    createdSlugs.length = 0;
  });

  async function openCreated(page: Page, fields: object) {
    await navigateAs(page, 'instructor', '/instructor/problems');
    const created = await apiAs(page, 'instructor', 'POST', '/api/instructor/problems/', {
      title: uniqueTitle('E2E Prompt Edit'),
      problem_type: 'prompt',
      function_signature: 'def total(nums: list[int], k: int) -> int:',
      reference_solution: TOTAL,
      test_cases: [{ inputs: [[1, 2, 3], 1], expected_output: 7 }],
      ...fields,
    });
    expect(created.status, JSON.stringify(created.data)).toBe(201);
    createdSlugs.push(created.data.slug);
    await goToEditProblem(page, created.data.slug);
    await openTab(page, 'stimulus');
    return created.data;
  }

  test('the function pane starts hidden and opens', async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await goToNewProblem(page, 'prompt');
    await expect(page.getByTestId('authoring-pane')).toBeHidden();
    await page.getByTestId('authoring-pane-show').click();
    await expect(page.getByTestId('authoring-pane')).toBeVisible();
    expect(await fitsWindow(page)).toBe(true);
    await page.getByTestId('authoring-pane-hide').click();
    await expect(page.getByTestId('authoring-pane')).toBeHidden();
    // What is missing in it can be reached from the list
    await page.getByTestId('authoring-missing-function_signature').click();
    await expect(page.locator('#signature_name')).toBeFocused();
    // Prompt has no hints to write (#339)
    await expect(page.getByTestId('authoring-tab-hints')).toHaveCount(0);
  });

  test('create Prompt with an image', async ({ page }) => {
    await writeTotal(page, uniqueTitle('E2E Prompt Create'));
    await page.getByTestId('stimulus-mode').selectOption('image');
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'true');
    await page.getByTestId('authoring-field-image_url').fill('test-image.png');
    await expect(page.getByTestId('authoring-section-stimulus')).toContainText('This is not a web address');
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'true');
    await page.getByTestId('authoring-field-image_url').fill('https://example.com/test-image.png');
    await page.getByTestId('authoring-field-image_alt_text').fill('A flowchart of the algorithm');

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    expect(await verifyProblemExists(page, slug)).toMatchObject({
      problem_type: 'prompt',
      display_mode: 'image',
      image_url: 'https://example.com/test-image.png',
      image_alt_text: 'A flowchart of the algorithm',
    });
  });

  test('create Prompt with a call table from the tests and the reference', async ({ page }) => {
    await writeTotal(page, uniqueTitle('E2E Prompt Table'));
    await page.getByTestId('stimulus-mode').selectOption('function_table');
    await page.getByTestId('calls-copy').click();
    await expect(page.getByTestId('call-0-input-0')).toHaveValue('[1, 2, 3]');
    await fillShownCall(page, 1, ['[]', '4']);
    await page.getByTestId('calls-fill').click();
    await expect(page.getByTestId('call-1-return')).toHaveValue('4', { timeout: 30_000 });
    await expect(page.getByTestId('stimulus-preview')).toContainText('total(nums=[1, 2, 3], k=1)');

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    expect(await verifyProblemExists(page, slug)).toMatchObject({
      display_mode: 'function_table',
      display_data: { calls: [
        { args: [[1, 2, 3], 1], return_value: 7 }, { args: [[], 4], return_value: 4 },
      ] },
    });
  });

  test('create Prompt with a terminal session', async ({ page }) => {
    await writeTotal(page, uniqueTitle('E2E Prompt Terminal'));
    await page.getByTestId('stimulus-mode').selectOption('terminal');
    await page.getByTestId('run-0-line-0-text').fill('How many?');
    await page.getByTestId('run-0-add').click();
    await expect(page.getByTestId('run-0-line-1-text')).toBeFocused();
    await page.getByTestId('run-0-line-1-type').selectOption('input');
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'true');
    await page.getByTestId('run-0-line-1-text').fill('3');
    await expect(page.getByTestId('stimulus-preview')).toContainText('How many?');

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    expect(await verifyProblemExists(page, slug)).toMatchObject({
      display_mode: 'terminal',
      display_data: { runs: [{ interactions: [
        { type: 'output', text: 'How many?' }, { type: 'input', text: '3' },
      ] }] },
    });
  });

  test('edit Prompt: change the image, then show calls instead', async ({ page }) => {
    const { slug } = await openCreated(page, {
      image_url: 'https://example.com/original.png', image_alt_text: 'Original image',
    });
    await page.getByTestId('authoring-field-image_url').fill('https://example.com/updated.png');
    expect((await save(page, 'PUT')).status).toBe(200);
    expect(await verifyProblemExists(page, slug)).toMatchObject({
      image_url: 'https://example.com/updated.png', image_alt_text: 'Original image',
    });

    await page.getByTestId('stimulus-mode').selectOption('function_table');
    await fillShownCall(page, 0, ['[2]', '2'], '4');
    expect((await save(page, 'PUT')).status).toBe(200);
    expect(await verifyProblemExists(page, slug)).toMatchObject({
      display_mode: 'function_table', display_data: { calls: [{ args: [[2], 2], return_value: 4 }] },
    });
  });

  test('an unchanged call table is not sent again', async ({ page }) => {
    const { slug } = await openCreated(page, {
      display_mode: 'function_table',
      display_data: { schema_version: 1, calls: [{ args: [[1], 1], return_value: 2 }] },
    });
    const sent: Record<string, unknown>[] = [];
    page.on('request', (request) => {
      if (request.method() === 'PUT' && request.url().endsWith(`/problems/${slug}/`)) {
        sent.push(request.postDataJSON());
      }
    });
    expect((await save(page, 'PUT')).status).toBe(200);
    expect(sent[0]).toMatchObject({ display_mode: 'function_table' });
    expect(sent[0]).not.toHaveProperty('display_data');
  });

  test('delete Prompt and verify removal', async ({ page }) => {
    const { slug } = await openCreated(page, { image_url: 'https://example.com/del.png' });
    await deleteProblem(page);
    await verifyProblemDeleted(page, slug);
  });
});
