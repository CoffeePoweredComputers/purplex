/**
 * E2E Tests: Instructor MCQ Problem Authoring
 *
 * A multiple choice question in the authoring panel: the Question tab, beside
 * what students see of it. The type has no function, language or tests.
 */

import { test, expect, Page } from '@playwright/test';
import { navigateAs } from '../helpers/navigation';
import { apiAs } from '../helpers/api';
import { authoring, fitsWindow, openTab, save, saveNew } from '../helpers/authoring';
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

const OPTION_TEXTS = /^option-\d+-text$/;

/** Write a new question in the panel, without marking an option correct. */
async function writeQuestion(page: Page, title: string, question: string, options: string[]) {
  await goToNewProblem(page, 'mcq');
  await fillBasicInfo(page, { title, description: 'Test MCQ problem' });
  await openTab(page, 'question');
  await page.getByTestId('authoring-field-question_text').fill(question);
  for (const [i, text] of options.entries()) {
    if (await page.getByTestId(OPTION_TEXTS).count() <= i) {
      await page.getByTestId('option-add').click();
    }
    await page.getByTestId(`option-${i}-text`).fill(text);
  }
}

const markCorrect = (page: Page, index: number) => page.getByTestId(`option-${index}-correct`).check();

test.describe('MCQ Problem Authoring', () => {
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
      title: uniqueTitle('E2E MCQ Edit'),
      problem_type: 'mcq',
      question_text: 'Capital of France?',
      options: [
        { id: 'a', text: 'London', is_correct: false },
        { id: 'b', text: 'Paris', is_correct: true, explanation: 'On the Seine.' },
        { id: 'c', text: 'Berlin', is_correct: false },
      ],
      ...fields,
    });
    expect(created.status, JSON.stringify(created.data)).toBe(201);
    createdSlugs.push(created.data.slug);
    await goToEditProblem(page, created.data.slug);
    await openTab(page, 'question');
    return created.data;
  }

  test('create MCQ with 4 options and 1 correct answer', async ({ page }) => {
    const title = uniqueTitle('E2E MCQ Create');
    await writeQuestion(page, title, 'What is 2 + 2?', ['3', '4', '5', '22']);
    await markCorrect(page, 1);
    await page.getByTestId('option-1-explanation').fill('Two and two make four.');

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    const data = await verifyProblemExists(page, slug);
    expect(data).toMatchObject({
      title,
      problem_type: 'mcq',
      question_text: 'What is 2 + 2?',
      allow_multiple: false,
      shuffle_options: false,
    });
    expect(data.options.map((o: { text: string; is_correct: boolean }) => [o.text, o.is_correct]))
      .toEqual([['3', false], ['4', true], ['5', false], ['22', false]]);
    expect(data.options[1].explanation).toBe('Two and two make four.');
  });

  test('create multi-select MCQ with 2 correct answers', async ({ page }) => {
    await writeQuestion(page, uniqueTitle('E2E MCQ MultiSelect'), 'Select all prime numbers', ['2', '4', '7', '9']);
    await page.getByTestId('authoring-field-allow_multiple').check();
    await page.getByTestId('authoring-field-shuffle_options').check();
    await markCorrect(page, 0);
    await markCorrect(page, 2);

    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    const data = await verifyProblemExists(page, slug);
    expect(data).toMatchObject({ allow_multiple: true, shuffle_options: true });
    expect(data.options.filter((o: { is_correct: boolean }) => o.is_correct).map((o: { text: string }) => o.text))
      .toEqual(['2', '7']);
  });

  test('two correct answers need the setting that allows them', async ({ page }) => {
    await openCreated(page, {
      options: [
        { id: 'a', text: '2', is_correct: true },
        { id: 'b', text: '3', is_correct: true },
        { id: 'c', text: '4', is_correct: false },
      ],
      allow_multiple: true,
    });
    await page.getByTestId('authoring-field-allow_multiple').uncheck();
    await expect(page.getByTestId('options-message')).toContainText('Several options are marked');
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'true');
    await page.getByTestId('option-1-correct').uncheck();
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'false');
    expect((await save(page, 'PUT')).data).toMatchObject({ allow_multiple: false });
  });

  test('save is blocked without question text', async ({ page }) => {
    await writeQuestion(page, uniqueTitle('E2E MCQ NoQuestion'), '', ['Option A', 'Option B']);
    await markCorrect(page, 0);
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'true');
    await openTab(page, 'basics');
    await page.getByTestId('authoring-missing-question_text').click();
    await expect(page.locator('#question_text')).toBeFocused();
    await page.locator('#question_text').fill('Which one?');
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'false');
  });

  test('save is blocked until an option is marked correct', async ({ page }) => {
    await writeQuestion(page, uniqueTitle('E2E MCQ NoCorrect'), 'Which one?', ['Option A', 'Option B']);
    await expect(page.getByTestId('options-message')).toHaveText('Mark the correct answer.');
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'true');
    await markCorrect(page, 1);
    await expect(page.getByTestId('options-message')).toHaveCount(0);
    await expect(page.locator(authoring.save)).toHaveAttribute('aria-disabled', 'false');
  });

  test('a question has two to six options', async ({ page }) => {
    await goToNewProblem(page, 'mcq');
    await openTab(page, 'question');
    await expect(page.getByTestId(OPTION_TEXTS)).toHaveCount(2);
    await expect(page.getByTestId('option-0-remove')).toHaveAttribute('aria-disabled', 'true');
    for (let count = 3; count <= 6; count++) {
      await page.getByTestId('option-add').click();
      await expect(page.getByTestId(OPTION_TEXTS)).toHaveCount(count);
      await expect(page.getByTestId(`option-${count - 1}-text`)).toBeFocused();
    }
    await expect(page.getByTestId('option-add')).toHaveAttribute('aria-disabled', 'true');
    await expect(page.getByTestId('option-0-remove')).toHaveAttribute('aria-disabled', 'false');
  });

  test('edit MCQ: change correct answer and verify persistence', async ({ page }) => {
    const { slug } = await openCreated(page, {});
    await openTab(page, 'basics');
    await expect(page.locator('#problem_type')).toBeDisabled();
    await openTab(page, 'question');
    await markCorrect(page, 2);
    expect((await save(page, 'PUT')).status).toBe(200);
    const { options } = await verifyProblemExists(page, slug);
    expect(options.map((o: { id: string; is_correct: boolean }) => [o.id, o.is_correct]))
      .toEqual([['a', false], ['b', false], ['c', true]]);
    expect(options[1].explanation).toBe('On the Seine.');
  });

  test('edit MCQ: change question and option text, and add an option', async ({ page }) => {
    const { slug } = await openCreated(page, {});
    await page.getByTestId('authoring-field-question_text').fill('Updated question');
    await page.getByTestId('option-0-text').fill('Updated A');
    await page.getByTestId('option-add').click();
    await page.getByTestId('option-3-text').fill('New D');
    expect((await save(page, 'PUT')).status).toBe(200);
    const data = await verifyProblemExists(page, slug);
    expect(data.question_text).toBe('Updated question');
    expect(data.options.map((o: { text: string }) => o.text)).toEqual(['Updated A', 'Paris', 'Berlin', 'New D']);
    expect(data.options.slice(0, 3).map((o: { id: string }) => o.id)).toEqual(['a', 'b', 'c']);
  });

  test('the pane shows the question as students get it, with its result', async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await openCreated(page, {});
    const preview = page.getByTestId('student-preview');
    await expect(preview).toContainText('Capital of France?');
    await page.getByTestId('option-0-text').fill('Lyon');
    await expect(preview).toContainText('Lyon');

    await preview.locator('.mcq-option', { hasText: 'Lyon' }).click();
    await preview.getByRole('button', { name: 'Submit Answer' }).click();
    await expect(preview).toContainText('Incorrect');
    await expect(preview).toContainText('On the Seine.');
    await page.getByTestId('preview-answering').click();
    await preview.locator('.mcq-option', { hasText: 'Paris' }).click();
    await page.getByTestId('preview-result').click();
    await expect(preview).toContainText('Correct!');
    expect(await fitsWindow(page)).toBe(true);

    // Answering is not an edit
    await page.getByTestId('option-0-text').fill('London');
    await expect(page.locator(authoring.status)).toHaveText('No changes');
  });

  test('tags persist after save', async ({ page }) => {
    await writeQuestion(page, uniqueTitle('E2E MCQ Tags'), 'Tag test question', ['A', 'B']);
    await markCorrect(page, 0);
    await openTab(page, 'basics');
    for (const tag of ['loops', 'basics']) {
      await page.locator('#tags').fill(tag);
      await page.locator('#tags').press('Enter');
    }
    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    expect((await verifyProblemExists(page, slug)).tags).toEqual(['loops', 'basics']);
  });

  test('delete MCQ and verify removal', async ({ page }) => {
    await writeQuestion(page, uniqueTitle('E2E MCQ Delete'), 'Throwaway?', ['Yes', 'No']);
    await markCorrect(page, 0);
    const { slug } = await saveNew(page);
    createdSlugs.push(slug);
    await goToEditProblem(page, slug);
    await deleteProblem(page);
    await verifyProblemDeleted(page, slug);
  });
});
