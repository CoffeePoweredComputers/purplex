/**
 * E2E Tests: Instructor Probeable Code Problem Authoring
 *
 * A Probeable Code problem in the authoring panel: the function with "Try a
 * question" under it, its tests, and the Questions tab.
 */

import { test, expect, Page } from '@playwright/test';
import { navigateAs } from '../helpers/navigation';
import { apiAs } from '../helpers/api';
import {
  addTest,
  authoring,
  fillCall,
  openTab,
  save,
  saveNew,
  setCode,
  setSignature,
  testValues,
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

const ROUNDED = 'def rounded(x: int, up: bool) -> int:\n    return (x + 9) // 10 * 10 if up else x // 10 * 10\n';

/** Write a new problem that rounds to tens, except for its tests. */
async function writeRounded(page: Page, title: string) {
  await goToNewProblem(page, 'probeable_code');
  await fillBasicInfo(page, { title, description: 'Round the number to tens.' });
  await setSignature(page, { name: 'rounded', params: [['x', 'int'], ['up', 'bool']], returns: 'int' });
  await setCode(page, 'reference_solution', ROUNDED);
  await page.getByTestId('signature-done').click();
}

test.describe('Probeable Code Problem Authoring', () => {
  const createdSlugs: string[] = [];

  test.afterEach(async ({ page }) => {
    for (const slug of createdSlugs) {
      await cleanupProblem(page, slug).catch(() => {});
    }
    createdSlugs.length = 0;
  });

  test('create ProbeableCode with question limits', async ({ page }) => {
    await writeRounded(page, uniqueTitle('E2E ProbCode Create'));
    await expect(page.getByTestId('basics-client-guide')).toContainText('Leave it incomplete on purpose');
    await openTab(page, 'tests');
    await addTest(page, ['5', 'True'], '10');
    await openTab(page, 'probes');
    await page.getByTestId('probe-mode-cooldown').click();
    await page.locator('#max_probes').fill('4');
    await page.getByLabel('Submissions to refill').fill('2');
    await page.getByLabel('Questions per refill').fill('1');
    await page.getByLabel('Remind students to ask before they submit').check();

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    expect(await verifyProblemExists(page, slug)).toMatchObject({
      problem_type: 'probeable_code',
      function_name: 'rounded',
      probe_mode: 'cooldown',
      max_probes: 4,
      cooldown_attempts: 2,
      cooldown_refill: 1,
      probe_first_reminder: true,
      default_probe: null,
    });
  });

  test('a question becomes a test and the first question students see', async ({ page }) => {
    await writeRounded(page, uniqueTitle('E2E ProbCode Question'));
    const answer = page.getByTestId('try-question-result');
    await fillCall(page, 'try-question', ['12', 'yes']);
    await expect(page.getByTestId('try-question-1')).toHaveAttribute('aria-invalid', 'true');
    await expect(page.getByTestId('try-question-ask')).toHaveAttribute('aria-disabled', 'true');
    await fillCall(page, 'try-question', ['12', 'True']);
    await page.getByTestId('try-question-ask').click();
    await expect(answer).toHaveText('rounded(12, True) → 20', { timeout: 30_000 });

    await page.getByTestId('try-question-to-test').click();
    await expect(page.getByTestId('authoring-section-tests')).toBeVisible();
    expect((await testValues(page, 0)).map((value) => value.toLowerCase())).toEqual(['12', 'true', '20']);
    await page.getByTestId('try-question-to-first').click();
    await expect(page.getByTestId('default-probe-note')).toHaveText('Students first see rounded(12, True).');

    // The answer is about the code that gave it
    await setCode(page, 'reference_solution', ROUNDED.replace('+ 9', '+ 8'));
    await expect(answer).toHaveText('The client answers from your reference.');
    await setCode(page, 'reference_solution', ROUNDED);

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    expect(await verifyProblemExists(page, slug)).toMatchObject({
      default_probe: { x: 12, up: true },
      test_cases: [{ inputs: [12, true], expected_output: 20, is_hidden: false, is_sample: false }],
    });
  });

  test('a new problem is unlimited, and each limit says its bounds', async ({ page }) => {
    await writeRounded(page, uniqueTitle('E2E ProbCode Limits'));
    await openTab(page, 'tests');
    await addTest(page, ['5', 'True'], '10');
    await openTab(page, 'probes');
    await expect(page.getByTestId('probe-mode-explore')).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('input[type="number"]')).toHaveCount(0);

    await page.getByTestId('probe-mode-timed').click();
    await expect(page.locator('#max_probes')).toHaveValue('10');
    const seconds = page.getByLabel('Seconds until one comes back');
    await expect(seconds).toHaveValue('60');
    await seconds.fill('5');
    const section = page.getByTestId('authoring-section-probes');
    await expect(section).toContainText('Between 10 and 1800.');
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'true');
    await seconds.fill('10');
    await expect(section).not.toContainText('Between 10 and 1800.');
    // Emptied while typing another number
    await page.locator('#max_probes').fill('');
    await expect(section).toContainText('At least 1.');
    await page.locator('#max_probes').pressSequentially('25');
    await expect(page.locator('#max_probes')).toHaveValue('25');
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'false');
  });

  test('edit and delete ProbeableCode', async ({ page }) => {
    await navigateAs(page, 'instructor', '/instructor/problems');
    const created = await apiAs(page, 'instructor', 'POST', '/api/instructor/problems/', {
      title: uniqueTitle('E2E ProbCode Edit'),
      problem_type: 'probeable_code',
      description: 'Round the number to tens.',
      function_signature: 'def rounded(x: int, up: bool) -> int:',
      reference_solution: ROUNDED,
      probe_mode: 'timed',
      max_probes: 3,
      default_probe: { x: 1, up: false },
      test_cases: [{ inputs: [5, true], expected_output: 10 }],
    });
    expect(created.status, JSON.stringify(created.data)).toBe(201);
    const { slug } = created.data;
    createdSlugs.push(slug);

    await goToEditProblem(page, slug);
    await openTab(page, 'probes');
    await expect(page.getByTestId('default-probe-0')).toHaveValue('1');
    await expect(page.getByTestId('default-probe-1')).toHaveValue('False');
    await fillCall(page, 'default-probe', ['', '']);
    await page.locator('#max_probes').fill('6');
    expect((await save(page, 'PUT')).status).toBe(200);
    expect(await verifyProblemExists(page, slug)).toMatchObject({ max_probes: 6, default_probe: null });

    await goToEditProblem(page, slug);
    await deleteProblem(page);
    await verifyProblemDeleted(page, slug);
  });
});
