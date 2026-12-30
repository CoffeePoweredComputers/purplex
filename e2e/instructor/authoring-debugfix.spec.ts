/**
 * E2E Tests: Instructor Debug & Fix Problem Authoring
 *
 * The authoring panel of a debug_fix problem: create, run, edit, bug hints,
 * and delete, through the UI and checked through the API.
 */

import { test, expect } from '@playwright/test';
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

test.describe('Debug & Fix Problem Authoring', () => {
  const createdSlugs: string[] = [];

  test.afterEach(async ({ page }) => {
    for (const slug of createdSlugs) {
      await cleanupProblem(page, slug).catch(() => {});
    }
    createdSlugs.length = 0;
  });

  test('create DebugFix with buggy code and correct solution', async ({ page }) => {
    const title = uniqueTitle('E2E DebugFix Create');

    await goToNewProblem(page, 'debug_fix');
    await fillBasicInfo(page, { title, description: 'Find and fix the loop bug' });
    await setSignature(page, { name: 'sum_to_n', params: [['n', 'int']], returns: 'int' });
    await typeCode(page, 'reference_solution', 'def sum_to_n(n):\n    return sum(range(1, n + 1))');
    await openTab(page, 'tests');
    await addTest(page, ['5'], '15');

    // Everything but the bug is there
    await expect(page.locator(authoring.save)).toBeDisabled();
    await page.getByTestId('authoring-missing-buggy_code').click();
    await expect(page.locator('#buggy_code .ace_text-input')).toBeFocused();
    await page.getByTestId('bug-start').click();
    await expect(page.getByTestId('bug-check-result')).toContainText('same as the reference');
    await expect(page.locator(authoring.save)).toBeDisabled();
    await typeCode(page, 'buggy_code', 'def sum_to_n(n):\n    return sum(range(1, n))');

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);

    const data = await verifyProblemExists(page, slug);
    expect(data.title).toBe(title);
    expect(data.problem_type).toBe('debug_fix');
    expect(data.function_signature).toBe('def sum_to_n(n: int) -> int:');
    expect(data.buggy_code).toContain('range(1, n)');
    expect(data.reference_solution).toContain('range(1, n + 1)');
  });

  test('running the tests shows which pass, and checking the bug whether they catch it', async ({ page }) => {
    test.setTimeout(90_000);
    await goToNewProblem(page, 'debug_fix');
    await setSignature(page, { name: 'double', params: [['x', 'int']], returns: 'int' });
    await setCode(page, 'reference_solution', 'def double(x):\n    return x * 2');
    await openTab(page, 'tests');
    await addTest(page, ['2'], '4');
    await page.getByTestId('tests-run').click();
    await expect(page.getByTestId('test-0-result')).toHaveText('Pass', { timeout: 30000 });

    // 2 + 2 is also 4
    await openTab(page, 'bug');
    await setCode(page, 'buggy_code', 'def double(x):\n    return x + 2');
    await page.getByTestId('bug-check').click();
    const result = page.getByTestId('bug-check-result');
    await expect(result).toContainText('no test catches the bug', { timeout: 30000 });

    await openTab(page, 'tests');
    await addTest(page, ['3'], '6');
    await openTab(page, 'bug');
    await expect(result).toContainText('Check again');
    await page.getByTestId('bug-check').click();
    await expect(result).toContainText('fails 1 of 2 tests', { timeout: 30000 });
  });

  test('edit DebugFix: modify buggy code', async ({ page }) => {
    await navigateAs(page, 'instructor', '/instructor/problems');
    await page.waitForTimeout(500);

    const title = uniqueTitle('E2E DebugFix Edit');
    const createResult = await apiAs(page, 'instructor', 'POST', '/api/instructor/problems/', {
      title,
      problem_type: 'debug_fix',
      function_signature: 'def foo(x: int) -> int:',
      reference_solution: 'def foo(x):\n    return x - 1',
      buggy_code: 'def foo(x):\n    return x',
      description: 'Edit buggy code verification test',
      test_cases: [{ inputs: [5], expected_output: 4 }],
    });
    expect(createResult.status).toBe(201);
    const slug = createResult.data.slug;
    createdSlugs.push(slug);

    await goToEditProblem(page, slug);

    await openTab(page, 'bug');
    await typeCode(page, 'buggy_code', 'def foo(x):\n    return x + 1');
    expect((await save(page, 'PUT')).status).toBe(200);
    await expect(page.locator(authoring.status)).toHaveText('No changes');

    const data = await verifyProblemExists(page, slug);
    expect(data.buggy_code).toContain('return x + 1');
  });

  test('bug hints are stored in level order and must have a text', async ({ page }) => {
    await navigateAs(page, 'instructor', '/instructor/problems');
    const created = await apiAs(page, 'instructor', 'POST', '/api/instructor/problems/', {
      title: uniqueTitle('E2E DebugFix Hints'),
      problem_type: 'debug_fix',
      function_signature: 'def foo(x: int) -> int:',
      reference_solution: 'def foo(x):\n    return x - 1',
      buggy_code: 'def foo(x):\n    return x',
      description: 'Bug hints verification test',
      test_cases: [{ inputs: [5], expected_output: 4 }],
    });
    expect(created.status).toBe(201);
    createdSlugs.push(created.data.slug);
    await goToEditProblem(page, created.data.slug);
    await openTab(page, 'bug');

    await page.getByTestId('bug-hint-add').click();
    await expect(page.locator('#bug_hint_0')).toBeFocused();
    await expect(page.locator(authoring.save)).toBeDisabled();
    await page.locator('#bug_hint_0').fill('Check the return value');
    await expect(page.locator(authoring.save)).toBeEnabled();
    await page.getByRole('combobox', { name: 'Level of hint 1' }).selectOption('3');
    await page.getByTestId('bug-hint-add').click();
    await page.locator('#bug_hint_1').fill('Read it aloud');
    await page.getByRole('combobox', { name: 'Level of hint 2' }).selectOption('2');
    await expect(page.locator('#bug_hint_0')).toHaveValue('Read it aloud');

    expect((await save(page, 'PUT')).status).toBe(200);
    expect((await verifyProblemExists(page, created.data.slug)).bug_hints).toEqual([
      { level: 2, text: 'Read it aloud' },
      { level: 3, text: 'Check the return value' },
    ]);
  });

  test('delete DebugFix and verify removal', async ({ page }) => {
    await goToNewProblem(page, 'debug_fix');
    await fillBasicInfo(page, {
      title: uniqueTitle('E2E DebugFix Delete'),
      description: 'Problem created for delete verification',
    });
    await setSignature(page, { name: 'foo', params: [['x', 'int']], returns: 'int' });
    await setCode(page, 'reference_solution', 'def foo(x):\n    return x');
    await openTab(page, 'tests');
    await addTest(page, ['1'], '1');
    await openTab(page, 'bug');
    await setCode(page, 'buggy_code', 'def foo(x):\n    return x + 1');

    const { slug } = await saveNew(page);
    await goToEditProblem(page, slug);
    await deleteProblem(page);
    await verifyProblemDeleted(page, slug);
  });
});
