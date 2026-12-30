/**
 * E2E Tests: Instructor EiPL Problem Authoring
 *
 * The full lifecycle of an Explain in Plain Language problem in the authoring
 * panel: create via UI, verify via API, edit, run, hints, and delete.
 */

import { test, expect, Page } from '@playwright/test';
import { navigateAs } from '../helpers/navigation';
import { apiAs } from '../helpers/api';
import {
  addTest,
  authoring,
  openTab,
  save,
  saveNew,
  setCode,
  setSignature,
  typeCode,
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

const ADD = 'def add(a, b):\n    return a + b';

/** Write a new problem that adds two numbers, except for its tests. */
async function writeAdd(page: Page, title: string) {
  await goToNewProblem(page, 'eipl');
  await fillBasicInfo(page, { title, description: 'Adds two numbers' });
  await setSignature(page, { name: 'add', params: [['a', 'int'], ['b', 'int']], returns: 'int' });
  await setCode(page, 'reference_solution', ADD);
}

test.describe('EiPL Problem Authoring', () => {
  const createdSlugs: string[] = [];

  test.afterEach(async ({ page }) => {
    for (const slug of createdSlugs) {
      await cleanupProblem(page, slug).catch(() => {});
    }
    createdSlugs.length = 0;
  });

  async function createByApi(page: Page, title: string) {
    await navigateAs(page, 'instructor', '/instructor/problems');
    const created = await apiAs(page, 'instructor', 'POST', '/api/instructor/problems/', {
      title: uniqueTitle(title),
      problem_type: 'eipl',
      function_signature: 'def old(x: int) -> int:',
      reference_solution: 'def old(x):\n    return x',
      description: 'Test problem for editing workflow',
      test_cases: [{ inputs: [1], expected_output: 1 }],
    });
    expect(created.status).toBe(201);
    createdSlugs.push(created.data.slug);
    return created.data;
  }

  // -------------------------------------------------------------------
  // Create
  // -------------------------------------------------------------------

  test('create EiPL with signature, solution, and test cases', async ({ page }) => {
    const title = uniqueTitle('E2E EiPL Create');
    await writeAdd(page, title);
    // With the keyboard, as an author does
    await typeCode(page, 'reference_solution', ADD);
    await openTab(page, 'tests');
    await addTest(page, ['2', '3'], '5');
    await addTest(page, ['0', '0'], '0');
    await page.getByTestId('test-1-visibility').selectOption('hidden');

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);

    const data = await verifyProblemExists(page, slug);
    expect(data.title).toBe(title);
    expect(data.problem_type).toBe('eipl');
    expect(data.function_name).toBe('add');
    expect(data.function_signature).toBe('def add(a: int, b: int) -> int:');
    expect(data.reference_solution).toContain('return a + b');
    expect(data.test_cases).toMatchObject([
      { inputs: [2, 3], expected_output: 5, is_hidden: false },
      { inputs: [0, 0], expected_output: 0, is_hidden: true },
    ]);
  });

  test('the stub follows the signature, and a changed first line is offered', async ({ page }) => {
    await goToNewProblem(page, 'eipl');
    await setSignature(page, { name: 'add', params: [['a', 'int']], returns: 'int' });
    await page.getByTestId('insert-stub').click();
    const code = page.locator('#reference_solution .ace_content');
    await expect(code).toContainText('def add(a: int) -> int:');
    await setSignature(page, { name: 'plus', params: [['a', 'int']], returns: 'int' });
    await expect(code).toContainText('def plus(a: int) -> int:');

    await setCode(page, 'reference_solution', 'def plus(a: int) -> int:\n    return a');
    await setSignature(page, { name: 'plus', params: [['a', 'int'], ['b', 'int']], returns: 'int' });
    await expect(page.getByTestId('reference-status')).toContainText('does not match');
    await page.getByTestId('update-first-line').click();
    await expect(code).toContainText('def plus(a: int, b: int) -> int:');
    await expect(code).toContainText('return a');
    await expect(page.getByTestId('reference-status')).toHaveText('The first line matches the signature.');
  });

  // -------------------------------------------------------------------
  // Validation
  // -------------------------------------------------------------------

  test('save is blocked without function signature', async ({ page }) => {
    await goToNewProblem(page, 'eipl');
    await fillBasicInfo(page, { title: uniqueTitle('E2E EiPL NoSig'), description: 'Validation test problem' });
    await setCode(page, 'reference_solution', 'def foo():\n    return 42');
    await openTab(page, 'tests');
    await addTest(page, [], '42');

    await expect(page.getByRole('button', { name: /save/i })).toBeDisabled();
    await expect(page.locator(authoring.status)).toHaveText(/Can't save yet:\s*Signature$/);
  });

  test('save is blocked without reference solution', async ({ page }) => {
    await goToNewProblem(page, 'eipl');
    await fillBasicInfo(page, { title: uniqueTitle('E2E EiPL NoRef'), description: 'Validation test problem' });
    await setSignature(page, { name: 'foo', params: [['x', 'int']], returns: 'int' });
    await openTab(page, 'tests');
    await addTest(page, ['1'], '1');

    await expect(page.getByRole('button', { name: /save/i })).toBeDisabled();
    await expect(page.locator(authoring.status)).toHaveText(/Can't save yet:\s*Reference solution$/);
  });

  test('save is blocked without test cases', async ({ page }) => {
    await writeAdd(page, uniqueTitle('E2E EiPL NoTC'));

    await expect(page.getByRole('button', { name: /save/i })).toBeDisabled();
    await expect(page.locator(authoring.status)).toHaveText(/Can't save yet:\s*Tests$/);
  });

  // -------------------------------------------------------------------
  // Test Cases
  // -------------------------------------------------------------------

  test('running the tests shows which pass and what a failed one gave', async ({ page }) => {
    test.setTimeout(60_000);
    await writeAdd(page, uniqueTitle('E2E EiPL TestAll'));
    await openTab(page, 'tests');
    await addTest(page, ['2', '3'], '5');
    await addTest(page, ['2', '3'], '999'); // Wrong: 2 + 3 = 5
    await page.getByTestId('tests-run').click();

    await expect(page.getByTestId('test-0-result')).toHaveText('Pass', { timeout: 30000 });
    await expect(page.getByTestId('test-1-result')).toHaveText('Fail');
    await expect(page.getByTestId('test-row-1')).toContainText('The reference returned 5.');
    await expect(page.getByTestId('authoring-tab-tests')).toContainText('1 of 2 fail');
  });

  test('expected values from the reference count once they are confirmed', async ({ page }) => {
    test.setTimeout(60_000);
    await writeAdd(page, uniqueTitle('E2E EiPL Fill'));
    await openTab(page, 'tests');
    await addTest(page, ['2', '3'], '');
    await page.getByTestId('tests-fill').click();
    await expect(page.getByTestId('test-0-expected')).toHaveValue('5', { timeout: 30000 });
    await expect(page.locator(authoring.save)).toBeDisabled();
    await page.getByTestId('tests-fill-confirm').click();
    await expect(page.locator(authoring.save)).toBeEnabled();
  });

  test('add and remove test cases', async ({ page }) => {
    await goToNewProblem(page, 'eipl');
    await setSignature(page, { name: 'foo', params: [['x', 'int']], returns: 'int' });
    await openTab(page, 'tests');
    const rows = page.locator(authoring.testRow);

    await expect(rows).toHaveCount(0);
    for (const [i, value] of ['1', '2', '3'].entries()) {
      await addTest(page, [value], value);
      await expect(rows).toHaveCount(i + 1);
    }
    await page.getByRole('button', { name: 'Remove test 2' }).click();
    await expect(rows).toHaveCount(2);
    await expect(page.getByTestId('test-1-input-0')).toHaveValue('3');
  });

  test('a wide value suggests hiding the pane, and nothing hides by itself', async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await goToNewProblem(page, 'eipl');
    await setSignature(page, {
      name: 'foo', params: [['xs', 'list[int]'], ['ys', 'list[int]']], returns: 'int',
    });
    await openTab(page, 'tests');
    await addTest(page, ['[1]', '[2]'], '3');
    const hint = page.getByTestId('tests-hide-pane-hint');
    await expect(hint).toHaveCount(0);
    await page.getByTestId('test-0-input-0').fill('[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]');
    await expect(hint).toBeVisible();
    await expect(page.getByTestId('authoring-pane')).toBeVisible();
    await hint.getByRole('button').click();
    await expect(page.getByTestId('authoring-pane')).toBeHidden();
    await page.getByTestId('authoring-pane-show').click();
    await expect(page.getByTestId('authoring-pane')).toBeVisible();
  });

  // -------------------------------------------------------------------
  // Edit
  // -------------------------------------------------------------------

  test('edit EiPL: change function signature', async ({ page }) => {
    const { slug } = await createByApi(page, 'E2E EiPL EditSig');
    await goToEditProblem(page, slug);
    await setSignature(page, {
      name: 'new_func', params: [['x', 'int'], ['y', 'int']], returns: 'int',
    });
    // The tests have a new column to fill in
    await page.getByTestId('authoring-missing-test_cases').click();
    await expect(page.getByTestId('test-0-input-1')).toBeFocused();
    await page.getByTestId('test-0-input-1').fill('2');
    expect((await save(page, 'PUT')).status).toBe(200);

    const data = await verifyProblemExists(page, slug);
    expect(data.function_signature).toBe('def new_func(x: int, y: int) -> int:');
    expect(data.test_cases[0].inputs).toEqual([1, 2]);
  });

  test('edit EiPL: toggle levels', async ({ page }) => {
    const { slug } = await createByApi(page, 'E2E EiPL Seg');
    await goToEditProblem(page, slug);
    await openTab(page, 'levels');
    const toggle = page.getByRole('checkbox', { name: 'Classify explanations by level' });
    const wasChecked = await toggle.isChecked();
    await toggle.setChecked(!wasChecked);
    expect((await save(page, 'PUT')).status).toBe(200);

    await goToEditProblem(page, slug);
    await openTab(page, 'levels');
    await expect(toggle).toBeChecked({ checked: !wasChecked });
  });

  // -------------------------------------------------------------------
  // Hints
  // -------------------------------------------------------------------

  test('hint tabs switch content', async ({ page }) => {
    await goToNewProblem(page, 'eipl');
    await openTab(page, 'hints');
    await expect(page.getByTestId('hint-mapping-add')).toBeVisible();
    await page.getByRole('button', { name: 'Subgoals' }).click();
    await expect(page.getByTestId('hint-subgoal-add')).toBeVisible();
    await expect(page.getByTestId('hint-mapping-add')).toHaveCount(0);
    await page.getByRole('button', { name: 'Suggested trace' }).click();
    await expect(page.getByTestId('hint-call')).toBeVisible();
  });

  test('hints persist after save, and a row lights its lines', async ({ page }) => {
    await writeAdd(page, uniqueTitle('E2E EiPL HintPersist'));
    await openTab(page, 'tests');
    await addTest(page, ['1', '2'], '3');
    await openTab(page, 'hints');
    await page.getByRole('checkbox', { name: 'Offer this hint' }).check();
    await page.getByTestId('hint-mapping-add').click();
    await page.locator('#hint_mapping_0_from').fill('a');
    await expect(page.locator('#reference_solution .code-line-lit')).toHaveCount(2);
    await page.locator('#hint_mapping_0_to').fill('first');
    await page.getByRole('button', { name: 'Subgoals' }).click();
    await page.getByTestId('hint-subgoal-add').click();
    await page.locator('#hint_subgoal_0_title').fill('Header');
    await expect(page.locator('#reference_solution .code-line-lit')).toHaveCount(1);

    const hintsSaved = page.waitForResponse(
      (response) => response.url().includes('/hints/') && response.request().method() === 'PUT',
    );
    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    expect((await hintsSaved).status()).toBe(200);

    await goToEditProblem(page, slug);
    await openTab(page, 'hints');
    await expect(page.getByRole('checkbox', { name: 'Offer this hint' })).toBeChecked();
    await expect(page.locator('#hint_mapping_0_from')).toHaveValue('a');
    await expect(page.locator('#hint_mapping_0_to')).toHaveValue('first');
    await page.getByRole('button', { name: 'Subgoals' }).click();
    await expect(page.locator('#hint_subgoal_0_title')).toHaveValue('Header');
  });

  // -------------------------------------------------------------------
  // Delete
  // -------------------------------------------------------------------

  test('delete EiPL and verify removal', async ({ page }) => {
    await writeAdd(page, uniqueTitle('E2E EiPL Delete'));
    await openTab(page, 'tests');
    await addTest(page, ['1', '1'], '2');
    const { slug } = await saveNew(page);

    await goToEditProblem(page, slug);
    await deleteProblem(page);
    await verifyProblemDeleted(page, slug);
  });
});
