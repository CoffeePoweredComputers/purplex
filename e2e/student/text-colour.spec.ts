/**
 * E2E Tests: no gray text on the student problem pages (#234)
 *
 * Hints, labels and comments use the theme's primary text colour in both
 * themes. The embed has its own check in e2e/embed/demo.spec.ts.
 *
 * Seeded data: e2e-debugfix-1 (e2e-code p=0, its code has a comment),
 * e2e-probeable-spec-open (e2e-probeable p=5, editor placeholder) and
 * e2e-java-prompt-1 (e2e-languages p=2, locked Abstraction card).
 */
import { test, expect, Page } from '@playwright/test';
import { navigateAsFreshStudent, grantAiConsent } from '../helpers/users';
import { setTheme } from '../helpers/theme';

const SETS = '/courses/CS101-2024/problem-set';

/** The theme's primary text colour, as the browser computes it. */
async function primaryColour(page: Page): Promise<string> {
  return page.evaluate(() => {
    const el = document.createElement('span');
    el.style.color = 'var(--color-text-primary)';
    document.body.appendChild(el);
    const colour = getComputedStyle(el).color;
    el.remove();
    return colour;
  });
}

for (const theme of ['light', 'dark'] as const) {
  test(`${theme}: editor hint, line numbers, comments and placeholder`, async ({ page }) => {
    await navigateAsFreshStudent(page, `text-${theme}`, '/home');
    await setTheme(page, theme);

    await page.goto(`${SETS}/e2e-code?p=0`);
    const comment = page.locator('.ace_comment').first();
    await expect(comment).toBeVisible();
    const primary = await primaryColour(page);
    await expect(comment).toHaveCSS('color', primary);
    await expect(page.locator('.ace_gutter-cell').first()).toHaveCSS('color', primary);
    await expect(page.locator('.editor-escape-hint').first()).toHaveCSS('color', primary);

    await page.goto(`${SETS}/e2e-probeable?p=5`);
    const placeholder = page.locator('.ace_placeholder').first();
    await expect(placeholder).toBeVisible();
    await expect(placeholder).toHaveCSS('color', primary);
    await expect(placeholder).toHaveCSS('opacity', '1');
  });

  test(`${theme}: a locked feedback card is not faded`, async ({ page }) => {
    test.setTimeout(60_000);
    const user = await navigateAsFreshStudent(page, `locked-${theme}`, '/home');
    await grantAiConsent(page, user);
    await setTheme(page, theme);

    await page.goto(`${SETS}/e2e-languages?p=2`);
    await page.locator('#promptEditor .ace_text-input').first().focus();
    await page.keyboard.type('It returns the larger of the two numbers it is given.');
    await page.locator('#submitButton').click();

    const card = page.locator('.metric-card.status-locked');
    await expect(card).toBeVisible({ timeout: 45_000 });
    await expect(card).toHaveCSS('opacity', '1');
    await expect(card.locator('.card-description')).toHaveCSS('color', await primaryColour(page));
  });
}
