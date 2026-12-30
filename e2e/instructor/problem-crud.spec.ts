/**
 * E2E Tests -- Instructor Problem CRUD
 *
 * Tests the problem list (DataTable with search), and create/edit/delete
 * workflows via the ProblemEditorShell form. Uses unique slugs with
 * timestamps to avoid polluting shared state.
 *
 * Prerequisites:
 *   1. Django dev server running on :8000 with USE_MOCK_FIREBASE=true
 *   2. Vite dev server running on :5173
 *   3. Test users created: python manage.py create_test_users
 *   4. E2E data seeded: python manage.py seed_e2e_data
 *
 * Run: npx playwright test e2e/instructor/problem-crud.spec.ts
 */

import { test, expect } from '@playwright/test';
import { authoring, fitsWindow, openTab, waitForPanel } from '../helpers/authoring';
import { navigateAs, expectNoErrors } from '../helpers/navigation';

const PROBLEMS_URL = '/instructor/problems';

test.describe('Instructor Problem CRUD', () => {
  test('problem list shows seeded problems in DataTable', async ({ page }) => {
    await navigateAs(page, 'instructor', PROBLEMS_URL);

    // Wait for the DataTable to render (loading disappears, table appears)
    await page.locator('.data-table').waitFor({ state: 'visible', timeout: 15000 });

    // The seeded problems should appear in the table
    await expect(page.getByText('E2E: What is a variable?')).toBeVisible();
    await expect(page.getByText('E2E: Sum of List')).toBeVisible();

    await expectNoErrors(page);
  });

  test('search filter narrows problem list', async ({ page }) => {
    await navigateAs(page, 'instructor', PROBLEMS_URL);
    await page.locator('.data-table').waitFor({ state: 'visible', timeout: 15000 });

    // Use the search input (inside the #filters slot)
    const searchInput = page.locator('.search-input');
    await searchInput.fill('variable');

    // Wait for debounced search to take effect
    await page.waitForTimeout(500);

    // Only the MCQ problem title contains "variable"
    const rows = page.locator('.data-table tbody tr');
    const count = await rows.count();
    expect(count).toBeGreaterThanOrEqual(1);

    // Every visible row should contain the search term
    for (let i = 0; i < count; i++) {
      const rowText = await rows.nth(i).textContent();
      expect(rowText?.toLowerCase()).toContain('variable');
    }
  });

  test('search with no matches shows empty state', async ({ page }) => {
    await navigateAs(page, 'instructor', PROBLEMS_URL);
    await page.locator('.data-table, .empty-state, .error-state').first().waitFor({ state: 'visible', timeout: 15000 });

    const searchInput = page.locator('.search-input');
    await searchInput.fill('zzz_no_match_ever_xyz');

    await page.waitForTimeout(500);

    // DataTable empty state should show — wait for the table to disappear
    // and the empty-state div to become visible
    await expect(page.locator('.data-table')).not.toBeVisible({ timeout: 5000 });
    const emptyState = page.locator('.empty-state');
    await expect(emptyState).toBeVisible({ timeout: 5000 });
  });

  test('clicking "Add New Problem" navigates to new problem editor', async ({ page }) => {
    await navigateAs(page, 'instructor', PROBLEMS_URL);
    await page.locator('.data-table').waitFor({ state: 'visible', timeout: 15000 });

    // The "Add New Problem" button is in the header-actions slot
    const addButton = page.locator('.add-button');
    await expect(addButton).toBeVisible();
    await addButton.click();

    await page.waitForURL('**/instructor/problems/new', { timeout: 10000 });
    expect(page.url()).toContain('/instructor/problems/new');
  });

  test('new problem editor shows type selector and form', async ({ page }) => {
    await navigateAs(page, 'instructor', '/instructor/problems/new');

    await waitForPanel(page);

    // Header should indicate a new problem, which there is nothing of to delete
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('New problem');
    await expect(page.getByTestId('authoring-delete')).toHaveCount(0);

    // Type selector should be visible and enabled
    const typeSelect = page.locator('#problem_type');
    await expect(typeSelect).toBeVisible();
    await expect(typeSelect).toBeEnabled();
  });

  test('problem type selector changes the editor', async ({ page }) => {
    await navigateAs(page, 'instructor', '/instructor/problems/new');
    await waitForPanel(page);
    const typeSelect = page.locator('#problem_type');
    await expect(typeSelect).toBeEnabled();
    await expect(page.getByTestId('authoring-tab-levels')).toBeVisible();

    await typeSelect.selectOption('debug_fix');
    await expect(page.getByTestId('authoring-tab-bug')).toBeVisible();
    await expect(page.getByTestId('authoring-tab-levels')).toHaveCount(0);

    // A type without a function has what students see in the pane
    await typeSelect.selectOption('mcq');
    await expect(page.getByTestId('student-preview')).toBeVisible();
    await expect(page.getByTestId('authoring-tab-function')).toHaveCount(0);
    await typeSelect.selectOption('eipl');
    await expect(page.getByTestId('authoring-tab-levels')).toBeVisible();
  });

  test('save sends nothing while fields are empty and goes to the first one', async ({ page }) => {
    await navigateAs(page, 'instructor', '/instructor/problems/new');
    await waitForPanel(page);
    const writes: string[] = [];
    page.on('request', (request) => {
      if (request.method() !== 'GET') {writes.push(request.url());}
    });

    const saveBtn = page.getByRole('button', { name: /save/i });
    await expect(saveBtn).toBeDisabled();
    await expect(page.locator(authoring.status)).toContainText("Can't save yet:");
    // It is aria-disabled, so it can be reached and says what is missing
    await saveBtn.focus();
    await page.keyboard.press('Enter');
    await expect(page.locator('#title')).toBeFocused();
    expect(writes).toEqual([]);
  });

  test('leaving with unsaved changes asks first', async ({ page }) => {
    await navigateAs(page, 'instructor', '/instructor/problems/e2e-debugfix-1/edit');
    await waitForPanel(page);
    const messages: string[] = [];
    page.on('dialog', async (dialog) => {
      messages.push(dialog.message());
      await dialog.dismiss();
    });
    const toList = page.getByRole('link', { name: 'My Problems' });

    await page.locator('#title').fill('Not saved');
    await toList.click();
    await expect.poll(() => messages).toEqual([
      'This problem has unsaved changes. Leave without saving?',
    ]);
    expect(page.url()).toContain('/e2e-debugfix-1/edit');

    await page.locator('#title').fill('E2E: Fix the Loop');
    await expect(page.locator(authoring.status)).toHaveText('No changes');
    await toList.click();
    await page.waitForURL('**/instructor/problems');
    expect(messages).toHaveLength(1);
  });

  for (const [slug, sections] of [
    ['e2e-debugfix-1', ['basics', 'tests', 'bug']],
    ['e2e-prompt-1', ['basics', 'stimulus', 'tests', 'function', 'stimulus']],
    ['e2e-mcq-1', ['basics', 'question']],
  ] as const) {
    test(`the editor of ${slug} fills a laptop screen without scrolling the page`, async ({ page }) => {
      await page.setViewportSize({ width: 1366, height: 768 });
      await navigateAs(page, 'instructor', `/instructor/problems/${slug}/edit`);
      await waitForPanel(page);
      for (const section of sections) {
        await openTab(page, section);
        expect(await fitsWindow(page), section).toBe(true);
      }
      await expect(page.getByRole('link', { name: 'Privacy Policy' })).toBeInViewport();
      await expect(page.getByRole('link', { name: 'Terms of Service' })).toBeInViewport();
    });
  }

  test('edit an existing problem loads its data', async ({ page }) => {
    await navigateAs(page, 'instructor', PROBLEMS_URL);
    await page.locator('.data-table').waitFor({ state: 'visible', timeout: 15000 });

    // Find the edit button for the MCQ problem
    const mcqRow = page.locator('.data-table tbody tr').filter({ hasText: 'E2E: What is a variable?' });
    const editBtn = mcqRow.locator('.edit-button');
    await editBtn.click();

    // Should navigate to the edit page
    await page.waitForURL('**/instructor/problems/e2e-mcq-1/edit', { timeout: 10000 });

    // Wait for the editor to load the problem data
    await waitForPanel(page);

    // Header should name the problem, which can be deleted
    await expect(page.getByRole('heading', { level: 1 })).toContainText('E2E: What is a variable?');
    await expect(page.getByTestId('authoring-delete')).toBeVisible();

    // Type selector should be disabled in edit mode
    const typeSelect = page.locator('#problem_type');
    await expect(typeSelect).toBeDisabled();
  });

  test('delete problem from editor shows confirmation dialog', async ({ page }) => {
    // Navigate to a problem's edit page
    await navigateAs(page, 'instructor', '/instructor/problems/e2e-refute-1/edit');
    await waitForPanel(page);

    // Wait for the Delete button to appear (indicates problem data loaded)
    const deleteBtn = page.getByTestId('authoring-delete');
    await expect(deleteBtn).toBeVisible({ timeout: 10000 });
    await deleteBtn.click();

    // Confirmation dialog should appear (inline dialog in ProblemEditorShell)
    const dialog = page.locator('.dialog-overlay');
    await expect(dialog).toBeVisible({ timeout: 5000 });

    // Dialog should have Cancel and Delete buttons
    await expect(dialog.locator('.btn-secondary').filter({ hasText: /cancel/i })).toBeVisible();
    await expect(dialog.locator('.btn-danger').filter({ hasText: /delete/i })).toBeVisible();

    // Cancel -- do not actually delete the seeded data
    await dialog.locator('.btn-secondary').click();
    await expect(dialog).not.toBeVisible();
  });

  test('delete problem from problem list shows browser confirm', async ({ page }) => {
    await navigateAs(page, 'instructor', PROBLEMS_URL);
    await page.locator('.data-table').waitFor({ state: 'visible', timeout: 15000 });

    // Set up dialog handler to dismiss (cancel) the native confirm dialog
    page.on('dialog', async (dialog) => {
      expect(dialog.type()).toBe('confirm');
      await dialog.dismiss();
    });

    // Click delete on a problem row
    const row = page.locator('.data-table tbody tr').filter({ hasText: 'E2E: Find Counterexample' });
    const deleteBtn = row.locator('.delete-button');
    await deleteBtn.click();

    // After dismissing, the problem should still be in the list
    await expect(row).toBeVisible();
  });
});
