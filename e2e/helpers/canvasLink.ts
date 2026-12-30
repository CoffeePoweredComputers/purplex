import { type Browser, expect } from '@playwright/test';
import { navigateAs } from './navigation';

/**
 * The address the seeded instructor gets with "Canvas link" on the page of one
 * of their problem sets, in a browser context of its own.
 *
 * `courseSite` is the name of the registration. Only a stack that has several
 * (the mock and a real Canvas) asks for it.
 */
export async function getCanvasLink(
  browser: Browser,
  problemSet: string,
  problemTitle: string,
  courseSite: string,
): Promise<string> {
  const context = await browser.newContext({ baseURL: 'http://localhost:5173' });
  try {
    const page = await context.newPage();
    await navigateAs(page, 'instructor', `/instructor/problem-sets/${problemSet}/edit`);
    const row = page.locator('.problem-item.selected').filter({ hasText: problemTitle });
    await row.getByRole('button', { name: 'Canvas link' }).click();
    const address = row.getByLabel('Address for the course site');
    const choice = row.getByLabel('Course site', { exact: true });
    await expect(address.or(choice)).toBeVisible();
    if (await choice.isVisible()) {
      await choice.selectOption({ label: courseSite });
    }
    await expect(address).toHaveValue(/^http:\/\/localhost:5173\/embed\/[\w-]{22}\/$/);
    await expect(row.getByText('Submission Type External Tool, paste this address')).toBeVisible();
    return await address.inputValue();
  } finally {
    await context.close();
  }
}
