/**
 * E2E Tests: Admin Problem & Course Authoring
 *
 * Admin shares the same Vue components as instructor but uses /api/admin/ endpoints.
 * These tests verify admin-specific workflows:
 * - Problem CRUD through admin routes
 * - Course creation with instructor assignment dropdown
 * - Admin data visibility (sees ALL problems, not just own)
 *
 * Verified via Playwright exploration scripts:
 * - Admin problem create: 201 via /api/admin/problems/
 * - Admin course form: instructor dropdown with real users
 * - Admin problem list: shows ALL problems (25 vs instructor's 9)
 */

import { test, expect, Page } from '@playwright/test';
import { navigateAs } from '../helpers/navigation';
import { apiAs } from '../helpers/api';
import {
  addTest,
  openTab,
  save,
  saveNew,
  setCode,
  setSignature,
  waitForPanel,
} from '../helpers/authoring';
import {
  fillBasicInfo,
  deleteProblem,
  uniqueTitle,
} from '../helpers/instructor';

/** Write and save a small EiPL problem in the admin's editor. */
async function createInEditor(page: Page, title: string) {
  await navigateAs(page, 'admin', '/admin/problems/new');
  await waitForPanel(page);
  await page.locator('#problem_type').selectOption('eipl');
  await fillBasicInfo(page, { title, description: 'Admin-created EiPL problem' });
  await setSignature(page, { name: 'add', params: [['a', 'int'], ['b', 'int']], returns: 'int' });
  await setCode(page, 'reference_solution', 'def add(a, b):\n    return a + b');
  await openTab(page, 'tests');
  await addTest(page, ['2', '3'], '5');
  return saveNew(page);
}

test.describe('Admin Problem Authoring', () => {
  const createdSlugs: string[] = [];

  test.afterEach(async ({ page }) => {
    for (const slug of createdSlugs) {
      await apiAs(page, 'admin', 'DELETE', `/api/admin/problems/${slug}/`).catch(() => {});
    }
    createdSlugs.length = 0;
  });

  test('create EiPL problem via admin route', async ({ page }) => {
    const title = uniqueTitle('E2E Admin EiPL');
    const { slug } = await createInEditor(page, title);
    createdSlugs.push(slug);

    // Verify via admin API
    const result = await apiAs(page, 'admin', 'GET', `/api/admin/problems/${slug}/`);
    expect(result.status).toBe(200);
    expect(result.data.title).toBe(title);
    expect(result.data.problem_type).toBe('eipl');
  });

  test('edit problem via admin route', async ({ page }) => {
    const { slug } = await createInEditor(page, uniqueTitle('E2E Admin Edit'));
    createdSlugs.push(slug);

    await page.goto(`/admin/problems/${slug}/edit`);
    await waitForPanel(page);
    await page.locator('#title').fill('Updated Admin Title');
    expect((await save(page, 'PUT')).status).toBe(200);

    const result = await apiAs(page, 'admin', 'GET', `/api/admin/problems/${slug}/`);
    expect(result.data.title).toBe('Updated Admin Title');
  });

  test('delete problem via admin route', async ({ page }) => {
    const { slug } = await createInEditor(page, uniqueTitle('E2E Admin Delete'));

    await page.goto(`/admin/problems/${slug}/edit`);
    await waitForPanel(page);
    await deleteProblem(page);

    const result = await apiAs(page, 'admin', 'GET', `/api/admin/problems/${slug}/`);
    expect(result.status).toBe(404);
  });

  test('admin problem list shows ALL problems (not just own)', async ({ page }) => {
    await navigateAs(page, 'admin', '/admin/problems');
    await page.locator('table').waitFor({ state: 'visible', timeout: 15000 });

    // Admin should see more problems than the instructor's ~10
    const rowCount = await page.locator('table tbody tr').count();
    expect(rowCount).toBeGreaterThan(10);
  });
});

test.describe('Admin Course Authoring', () => {
  const createdIds: string[] = [];

  test.afterEach(async ({ page }) => {
    for (const id of createdIds) {
      await apiAs(page, 'admin', 'DELETE', `/api/admin/courses/${id}/`).catch(() => {});
    }
    createdIds.length = 0;
  });

  test('course creation form shows instructor dropdown', async ({ page }) => {
    await navigateAs(page, 'admin', '/admin/courses/new');
    await page.waitForTimeout(2000);

    // Admin course form has an instructor selector
    const instructorSelect = page.locator('select').filter({
      has: page.locator('option:text("Select an instructor")'),
    });
    await expect(instructorSelect).toBeVisible({ timeout: 5000 });

    // Should have at least one instructor option
    const options = await instructorSelect.locator('option').allTextContents();
    expect(options.length).toBeGreaterThan(1); // "Select an instructor..." + actual instructors
  });

  test('create course with assigned instructor', async ({ page }) => {
    const courseId = `E2E-ADMIN-COURSE-${Date.now()}`;

    await navigateAs(page, 'admin', '/admin/courses/new');
    await page.waitForTimeout(2000);

    await page.getByPlaceholder('e.g., CS101-FALL2024').fill(courseId);
    await page.getByPlaceholder(/Introduction to/i).fill('Admin Created Course');
    await page.getByPlaceholder(/description/i).fill('Course with assigned instructor');

    // Select an instructor (pick the first real option, not "Select an instructor...")
    const instructorSelect = page.locator('select').filter({
      has: page.locator('option:text("Select an instructor")'),
    });
    const options = await instructorSelect.locator('option').allTextContents();
    if (options.length > 1) {
      // Select the second option (first real instructor)
      await instructorSelect.selectOption({ index: 1 });
    }

    const responsePromise = page.waitForResponse(
      r => r.url().includes('/api/') && r.request().method() === 'POST',
      { timeout: 10000 },
    );
    await page.getByRole('button', { name: /create course/i }).click();
    const response = await responsePromise;
    expect(response.status()).toBe(201);
    createdIds.push(courseId);
  });
});

test.describe('Admin Submissions', () => {
  test('submissions page loads', async ({ page }) => {
    await navigateAs(page, 'admin', '/admin/submissions');
    await page.waitForTimeout(3000);

    // The page should render without errors (table or empty state)
    const table = page.locator('table');
    const emptyState = page.locator('text=No submissions');
    const hasContent = await table.isVisible().catch(() => false) ||
                       await emptyState.isVisible().catch(() => false);
    expect(hasContent).toBeTruthy();
  });
});
