/**
 * E2E Tests: Authoring Java and C problems
 *
 * The language selector (#programming_language) lists the languages the server
 * enables for the chosen problem type, and is hidden when only Python is left.
 * The signature is a form, which writes the canonical def string into
 * function_signature. Debug-fix and EiPL are written in the authoring panel;
 * the other types still in their own forms.
 *
 * Needs ENABLED_PROGRAMMING_LANGUAGES=python,java,c on the server and the
 * sandbox image (Test All Cases compiles and runs the reference solution).
 */

import { test, expect, Page } from '@playwright/test';
import {
  goToNewProblem,
  fillBasicInfo,
  verifyProblemExists,
  cleanupProblem,
  uniqueTitle,
} from '../helpers/instructor';
import {
  addTest,
  authoring,
  openTab,
  saveNew,
  setCode,
  setSignature,
  testValues,
  waitForPanel,
} from '../helpers/authoring';
import { navigateAs } from '../helpers/navigation';
import { apiAs } from '../helpers/api';

/** Set an Ace editor's text through Ace itself, in a type's own form. */
async function setAce(page: Page, index: number, text: string) {
  const editor = page.locator('.problem-form .ace_editor').nth(index);
  await editor.waitFor({ state: 'visible' });
  await editor.evaluate((el: any, value: string) => {
    el.env.editor.setValue(value, -1);
  }, text);
  await page.waitForTimeout(300);
}

const JAVA_REFERENCE = `public static int triple(int x) {
    return x * 3;
}`;
const JAVA_BUGGY = `public static int triple(int x) {
    return x + 3;
}`;

test.describe('Java and C authoring', () => {
  const createdSlugs: string[] = [];

  test.afterEach(async ({ page }) => {
    for (const slug of createdSlugs) {
      await cleanupProblem(page, slug).catch(() => {});
    }
    createdSlugs.length = 0;
  });

  test('author a Java Debug & Fix problem through the UI', async ({ page }) => {
    test.setTimeout(90_000);
    const title = uniqueTitle('E2E Java DebugFix');

    await goToNewProblem(page, 'debug_fix');
    await page.locator('#programming_language').selectOption('java');
    await fillBasicInfo(page, { title, description: 'Triple the number' });
    await setSignature(page, { name: 'triple', params: [['x', 'int']], returns: 'int' });
    await expect(page.getByTestId('signature-text')).toHaveText('public static int triple(int x)');
    await setCode(page, 'reference_solution', JAVA_REFERENCE);

    await openTab(page, 'tests');
    await addTest(page, ['4'], '12');
    await openTab(page, 'bug');
    await setCode(page, 'buggy_code', JAVA_BUGGY);

    // The reference solution compiles and passes before the problem is saved.
    await openTab(page, 'tests');
    await page.getByTestId('tests-run').click();
    await expect(page.getByTestId('test-0-result')).toHaveText('Pass', { timeout: 30_000 });

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);

    const data = await verifyProblemExists(page, slug);
    expect(data.programming_language).toBe('java');
    // The form writes the def with a trailing colon, as Python authors type it.
    expect(data.function_signature).toBe('def triple(x: int) -> int:');
    expect(data.reference_solution).toContain('return x * 3;');
    expect(data.buggy_code).toContain('return x + 3;');
  });

  test('a seeded Java problem loads with Java signature, types and booleans', async ({ page }) => {
    // Seeded by seed_e2e_data (owned by admin): isSorted(int[] nums) -> boolean,
    // tests [1, 2, 3] -> true, [3, 1] -> false, [1, 1, 2] -> true, [] -> true.
    await navigateAs(page, 'admin', '/admin/problems/e2e-java-debugfix-1/edit');
    await waitForPanel(page);

    await expect(page.locator('#programming_language')).toHaveValue('java');
    await expect(page.getByTestId('signature-text')).toHaveText(
      'public static boolean isSorted(int[] nums)',
    );
    await page.getByTestId('signature-edit').click();
    await expect(page.getByTestId('signature-name')).toHaveValue('isSorted');
    await expect(page.getByRole('textbox', { name: 'Name of parameter 1' })).toHaveValue('nums');
    await expect(page.getByRole('combobox', { name: 'Type of parameter 1' })).toHaveValue('list[int]');
    await expect(page.getByTestId('signature-return')).toHaveValue('bool');

    await openTab(page, 'tests');
    await expect(page.locator(authoring.testRow)).toHaveCount(4);
    expect(await testValues(page, 0)).toEqual(['[1,2,3]', 'true']);
    expect(await testValues(page, 1)).toEqual(['[3,1]', 'false']);
    expect(await testValues(page, 3)).toEqual(['[]', 'true']);

    // Only Java's type names: no Python ones (list[int], bool) beside them.
    const head = page.getByRole('columnheader');
    await expect(head.nth(1)).toHaveText(/^\s*nums\s*int\[\]\s*$/);
    await expect(head.nth(2)).toHaveText(/^\s*Expected\s*boolean\s*$/);
  });

  test('a Java boolean expected output still reads true after the first save', async ({ page }) => {
    await goToNewProblem(page, 'debug_fix');
    await page.locator('#programming_language').selectOption('java');
    await fillBasicInfo(page, {
      title: uniqueTitle('E2E Java Boolean'), description: 'Is the number even?',
    });
    await setSignature(page, { name: 'isEven', params: [['n', 'int']], returns: 'bool' });

    const isEven = 'public static boolean isEven(int n) {\n    return n % 2 == 0;\n}';
    await setCode(page, 'reference_solution', isEven);
    await openTab(page, 'tests');
    await addTest(page, ['4'], 'true');
    await openTab(page, 'bug');
    await setCode(page, 'buggy_code', isEven.replace('== 0', '== 1'));

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    const saved = await verifyProblemExists(page, slug);
    expect(saved.test_cases[0].expected_output).toBe(true);

    // The editor reloads the saved test cases.
    await openTab(page, 'tests');
    await expect(page.getByTestId('test-0-expected')).toHaveValue('true');
  });

  test('C renders arrays with a length parameter', async ({ page }) => {
    await goToNewProblem(page, 'eipl');
    await page.locator('#programming_language').selectOption('c');
    await setSignature(page, { name: 'total', params: [['nums', 'list[int]']], returns: 'int' });
    await expect(page.getByTestId('signature-text')).toHaveText(
      'int total(const int* nums, int nums_len)',
    );
  });

  for (const type of [
    'debug_fix',
    'eipl',
    'prompt',
    'probeable_code',
    'probeable_spec',
    'refute',
  ]) {
    test(`${type} offers Python, Java and C`, async ({ page }) => {
      await goToNewProblem(page, type);
      const options = page.locator('#programming_language option');
      await expect(options).toHaveText(['Python', 'Java', 'C']);
    });
  }

  test('switching a Java problem keeps Java where the type supports it', async ({ page }) => {
    await goToNewProblem(page, 'debug_fix');
    await page.locator('#programming_language').selectOption('java');

    await page.locator('#problem_type').selectOption({ label: 'Refute: Find Counterexample' });
    await expect(page.locator('#programming_language')).toHaveValue('java');

    await page.locator('#problem_type').selectOption({ label: 'Multiple Choice Question' });
    await expect(page.locator('#programming_language')).toHaveCount(0);

    await page.locator('#problem_type').selectOption({ label: 'Debug and Fix Code' });
    await expect(page.locator('#programming_language')).toHaveValue('python');
  });

  test('mcq offers no language choice (no code to run)', async ({ page }) => {
    await goToNewProblem(page, 'mcq');
    // The form has loaded: the title field is there, the selector is not.
    await expect(page.locator('#title')).toBeVisible();
    await expect(page.locator('#programming_language')).toHaveCount(0);
    await expect(page.locator('#signature_rendered')).toHaveCount(0);
  });

  test('author a Java Probeable Code problem, which can then be probed', async ({ page }) => {
    test.setTimeout(90_000);
    const title = uniqueTitle('E2E Java Probeable');

    await goToNewProblem(page, 'probeable_code');
    await page.locator('#programming_language').selectOption('java');
    await fillBasicInfo(page, { title, description: 'Discover the method' });

    await page.locator('#function_signature').fill('triple');
    await page.getByRole('button', { name: '+ Add parameter' }).click();
    await page.getByRole('textbox', { name: 'Name of parameter 1' }).fill('x');
    await page.getByRole('combobox', { name: 'Type of parameter 1' }).selectOption('int');
    await page.locator('#signature_return_type').selectOption('int');
    await expect(page.locator('#signature_rendered')).toHaveValue(
      'public static int triple(int x)',
    );
    await setAce(page, 0, JAVA_REFERENCE);

    await page.getByRole('button', { name: '+ Add Test' }).click();
    const params = page.locator('.test-case').last().locator('.param-input');
    await expect(params).toHaveCount(2);
    await params.nth(0).fill('4');
    await params.nth(1).fill('12');

    const saveResponse = page.waitForResponse(
      (resp) => resp.url().includes('/api/instructor/problems') && resp.request().method() === 'POST',
    );
    await page.getByRole('button', { name: /save/i }).click();
    const response = await saveResponse;
    const body = await response.json();
    expect(response.status(), JSON.stringify(body)).toBe(201);
    createdSlugs.push(body.slug);

    const data = await verifyProblemExists(page, body.slug);
    expect(data.problem_type).toBe('probeable_code');
    expect(data.programming_language).toBe('java');
    expect(data.function_signature).toBe('def triple(x: int) -> int:');

    // The saved problem's oracle compiles and answers.
    const probed = await apiAs(page, 'instructor', 'POST', `/api/problems/${body.slug}/probe/`, {
      input: { x: 5 },
    });
    expect(probed.status, JSON.stringify(probed.data)).toBe(200);
    expect(probed.data).toMatchObject({ success: true, result: 15, error: null });
  });

  test('a Java Refute problem saves once its predicate is Python and its reference compiles', async ({
    page,
  }) => {
    test.setTimeout(90_000);
    await goToNewProblem(page, 'refute');
    await page.locator('#programming_language').selectOption('java');
    await fillBasicInfo(page, {
      title: uniqueTitle('E2E Java Refute'),
      description: 'Find a counterexample',
    });
    await page.getByPlaceholder(/always returns a positive/i).fill('triple is always larger');
    const predicate = page.getByPlaceholder(/result > 0/i);
    await predicate.fill('result > x && x < 100');

    await page.locator('#function_signature').fill('triple');
    await page.getByRole('button', { name: '+ Add parameter' }).click();
    await page.getByRole('textbox', { name: 'Name of parameter 1' }).fill('x');
    await page.getByRole('combobox', { name: 'Type of parameter 1' }).selectOption('int');
    await page.locator('#signature_return_type').selectOption('int');
    await setAce(page, 0, JAVA_REFERENCE);

    const save = async () => {
      const saveResponse = page.waitForResponse(
        (resp) => resp.url().includes('/api/instructor/problems') && resp.request().method() === 'POST',
      );
      await page.getByRole('button', { name: /save/i }).click();
      return saveResponse;
    };
    const refused = await save();
    expect(refused.status()).toBe(400);
    expect(JSON.stringify(await refused.json())).toContain('must be a Python expression');

    // Refute has no Test All Cases, so saving compiles the reference solution.
    await predicate.fill('result > x and x < 100');
    await setAce(page, 0, JAVA_REFERENCE.replace(';', ''));
    const broken = await save();
    expect(broken.status()).toBe(400);
    expect(JSON.stringify(await broken.json())).toContain("';' expected");
    await expect(page.getByText(/reference solution does not compile/i).first()).toBeVisible();

    await setAce(page, 0, JAVA_REFERENCE);
    const saved = await save();
    const body = await saved.json();
    expect(saved.status(), JSON.stringify(body)).toBe(201);
    createdSlugs.push(body.slug);
    expect((await verifyProblemExists(page, body.slug)).programming_language).toBe('java');
  });
});
