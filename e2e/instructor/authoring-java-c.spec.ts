/**
 * E2E Tests: Authoring Java and C problems
 *
 * The language selector (BasicInfoSection, #programming_language) lists the
 * languages the server enables for the chosen problem type, and is hidden
 * when only Python is left. For a language other than Python the free-text
 * def input is replaced by the structured SignatureForm, which writes the
 * canonical def string into function_signature.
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
import { navigateAs } from '../helpers/navigation';
import { apiAs } from '../helpers/api';

/** Set an Ace editor's text through Ace itself (index 0 = reference, 1 = buggy). */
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
    const language = page.locator('#programming_language');
    await expect(language).toBeVisible();
    await language.selectOption('java');

    await fillBasicInfo(page, { title, description: 'Triple the number' });

    // Structured signature form instead of the def text box.
    await page.locator('#function_signature').fill('triple');
    await page.getByRole('button', { name: '+ Add parameter' }).click();
    await page.getByRole('textbox', { name: 'Name of parameter 1' }).fill('x');
    await page.getByRole('combobox', { name: 'Type of parameter 1' }).selectOption('int');
    await page.locator('#signature_return_type').selectOption('int');
    await expect(page.locator('#signature_rendered')).toHaveValue(
      'public static int triple(int x)',
    );

    await setAce(page, 0, JAVA_REFERENCE);
    await setAce(page, 1, JAVA_BUGGY);

    await page.getByRole('button', { name: '+ Add Test' }).click();
    const params = page.locator('.test-case').last().locator('.param-input');
    await expect(params).toHaveCount(2);
    await params.nth(0).fill('4');
    await params.nth(1).fill('12');

    // The reference solution compiles and passes before the problem is saved.
    const testAll = page.getByRole('button', { name: 'Test All Cases' });
    await expect(testAll).toBeEnabled();
    await testAll.click();
    await expect(page.locator('.status-badge.status-passed')).toHaveCount(1, { timeout: 30_000 });
    await expect(page.locator('.status-badge.status-failed')).toHaveCount(0);

    const saveResponse = page.waitForResponse(
      (resp) => resp.url().includes('/api/instructor/problems') && resp.request().method() === 'POST',
    );
    await page.getByRole('button', { name: /save/i }).click();
    const response = await saveResponse;
    const body = await response.json();
    expect(response.status(), JSON.stringify(body)).toBe(201);
    createdSlugs.push(body.slug);

    const data = await verifyProblemExists(page, body.slug);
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
    await page.locator('.problem-form').waitFor({ state: 'visible', timeout: 15_000 });

    await expect(page.locator('#programming_language')).toHaveValue('java');
    await expect(page.locator('#function_signature')).toHaveValue('isSorted');
    await expect(page.getByRole('textbox', { name: 'Name of parameter 1' })).toHaveValue('nums');
    await expect(page.getByRole('combobox', { name: 'Type of parameter 1' })).toHaveValue('list[int]');
    await expect(page.locator('#signature_return_type')).toHaveValue('bool');
    await expect(page.locator('#signature_rendered')).toHaveValue(
      'public static boolean isSorted(int[] nums)',
    );

    const rows = page.locator('.test-case');
    await expect(rows).toHaveCount(4);
    const values = async (index: number) =>
      rows.nth(index).locator('.param-input').evaluateAll(
        (inputs) => inputs.map((input) => (input as HTMLInputElement).value),
      );
    expect(await values(0)).toEqual(['[1,2,3]', 'true']);
    expect(await values(1)).toEqual(['[3,1]', 'false']);
    expect(await values(3)).toEqual(['[]', 'true']);

    // Only Java's type names: no Python badge (List[int], bool) beside them.
    const labels = rows.first().locator('.param-expected-type');
    await expect(labels).toHaveText([': int[]', ': boolean']);
    await expect(page.locator('.param-type-badge')).toHaveCount(0);
  });

  test('a Java boolean expected output still reads true after the first save', async ({ page }) => {
    const title = uniqueTitle('E2E Java Boolean');
    await goToNewProblem(page, 'debug_fix');
    await page.locator('#programming_language').selectOption('java');
    await fillBasicInfo(page, { title, description: 'Is the number even?' });

    await page.locator('#function_signature').fill('isEven');
    await page.getByRole('button', { name: '+ Add parameter' }).click();
    await page.getByRole('textbox', { name: 'Name of parameter 1' }).fill('n');
    await page.getByRole('combobox', { name: 'Type of parameter 1' }).selectOption('int');
    await page.locator('#signature_return_type').selectOption('bool');

    const isEven = 'public static boolean isEven(int n) {\n    return n % 2 == 0;\n}';
    await setAce(page, 0, isEven);
    await setAce(page, 1, isEven.replace('== 0', '== 1'));

    await page.getByRole('button', { name: '+ Add Test' }).click();
    const params = page.locator('.test-case').last().locator('.param-input');
    await params.nth(0).fill('4');
    await params.nth(1).fill('true');

    const saveResponse = page.waitForResponse(
      (resp) => resp.url().includes('/api/instructor/problems') && resp.request().method() === 'POST',
    );
    await page.getByRole('button', { name: /save/i }).click();
    const response = await saveResponse;
    const body = await response.json();
    expect(response.status(), JSON.stringify(body)).toBe(201);
    createdSlugs.push(body.slug);
    const saved = await verifyProblemExists(page, body.slug);
    expect(saved.test_cases[0].expected_output).toBe(true);

    // The editor reloads the saved test cases.
    await expect(page.locator('.test-case').last().locator('.param-input').nth(1)).toHaveValue('true');
  });

  test('C renders arrays with a length parameter', async ({ page }) => {
    await goToNewProblem(page, 'eipl');
    await page.locator('#programming_language').selectOption('c');

    await page.locator('#function_signature').fill('total');
    await page.getByRole('button', { name: '+ Add parameter' }).click();
    await page.getByRole('textbox', { name: 'Name of parameter 1' }).fill('nums');
    await page.getByRole('combobox', { name: 'Type of parameter 1' }).selectOption('list[int]');
    await page.locator('#signature_return_type').selectOption('int');
    await expect(page.locator('#signature_rendered')).toHaveValue(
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
