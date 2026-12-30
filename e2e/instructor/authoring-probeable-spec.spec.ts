/**
 * E2E Tests: Instructor Probeable Spec Problem Authoring
 *
 * The same panel as Probeable Code, with the Levels tab that EiPL has: students
 * ask the client, then explain the function in words.
 */

import { test, expect } from '@playwright/test';
import {
  addTest,
  fillCall,
  openTab,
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

test.describe('Probeable Spec Problem Authoring', () => {
  const createdSlugs: string[] = [];

  test.afterEach(async ({ page }) => {
    for (const slug of createdSlugs) {
      await cleanupProblem(page, slug).catch(() => {});
    }
    createdSlugs.length = 0;
  });

  test('create ProbeableSpec with levels and a first question, then delete it', async ({ page }) => {
    await goToNewProblem(page, 'probeable_spec');
    await fillBasicInfo(page, {
      title: uniqueTitle('E2E ProbSpec Create'), description: 'Find out what the client wants.',
    });
    await setSignature(page, { name: 'mystery', params: [['x', 'int']], returns: 'int' });
    await setCode(page, 'reference_solution', 'def mystery(x: int) -> int:\n    y = x * x\n    return y\n');
    await page.getByTestId('signature-done').click();
    await openTab(page, 'tests');
    await addTest(page, ['4'], '16');
    await page.getByTestId('test-0-visibility').selectOption('example');

    await openTab(page, 'probes');
    const note = page.getByTestId('default-probe-note');
    await expect(note).toContainText('your first example test: mystery(4)');
    await fillCall(page, 'default-probe', ['3']);
    await expect(note).toHaveText('Students first see mystery(3).');

    await openTab(page, 'levels');
    await page.getByRole('checkbox', { name: 'Classify explanations by level' }).check();
    await page.locator('#levels_threshold').fill('3');
    await page.getByTestId('levels-high-prompt').fill('It squares the number.');
    await page.getByTestId('levels-high-add').click();
    const segment = page.getByTestId('levels-high-segment-0').locator('input');
    await segment.first().fill('squares');
    await segment.nth(1).fill('2-3');

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    expect(await verifyProblemExists(page, slug)).toMatchObject({
      problem_type: 'probeable_spec',
      default_probe: { x: 3 },
      segmentation_threshold: 3,
      segmentation_config: { examples: { relational: {
        prompt: 'It squares the number.', segments: ['squares'], code_lines: [[2, 3]],
      } } },
    });

    await goToEditProblem(page, slug);
    await openTab(page, 'levels');
    await expect(segment.first()).toHaveValue('squares');
    await deleteProblem(page);
    await verifyProblemDeleted(page, slug);
  });
});
