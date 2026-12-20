/**
 * E2E: the embed's interface language (`?lang=`, docs/integrations/EMBED.md
 * "Language"), on the demo host profile.
 *
 * The browser's own language is English in these projects, so an unsupported
 * code falls back to English.
 *
 * Prerequisites: as for demo.spec.ts (.github/workflows/e2e.yml, embed entry).
 */

import { test, expect } from '@playwright/test';
import { EMBEDS, openHost } from './host';

test.use({ locale: 'en-US' });

test.describe('Embed language', () => {
  test('?lang=es shows the notice in Spanish and sets <html lang="es">', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.eipl, { query: 'lang=es' });

    await expect(frame.getByRole('heading', { name: 'Antes de empezar' })).toBeVisible({
      timeout: 15_000,
    });
    await expect(frame.getByText('Tus respuestas se envían a un servicio de IA')).toBeVisible();
    await expect(frame.locator('html')).toHaveAttribute('lang', 'es');

    // The visitor's session asks for Spanish feedback.
    const session = page.waitForRequest(
      (request) => request.url().endsWith('/api/embed/session/') && request.method() === 'POST',
    );
    await frame.getByRole('button', { name: 'Empezar' }).click();
    expect((await session).postDataJSON()).toMatchObject({ language: 'es' });
    await expect(frame.locator('.embed-problem')).toBeVisible({ timeout: 15_000 });
    await expect(frame.getByText('Describe el código aquí').first()).toBeVisible();
  });

  test('?lang=mi shows the notice in Te Reo Māori and sets <html lang="mi">', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.eipl, { query: 'lang=mi' });

    await expect(frame.getByRole('heading', { name: 'I mua i tō tīmatanga' })).toBeVisible({
      timeout: 15_000,
    });
    await expect(frame.getByRole('button', { name: 'Tīmata' })).toBeVisible();
    await expect(frame.locator('html')).toHaveAttribute('lang', 'mi');
  });

  test('?lang=xx (not offered) falls back to English', async ({ page }) => {
    const frame = await openHost(page, 'demo', EMBEDS.eipl, { query: 'lang=xx' });

    await expect(frame.getByRole('heading', { name: 'Before you start' })).toBeVisible({
      timeout: 15_000,
    });
    await expect(frame.locator('html')).toHaveAttribute('lang', 'en');
  });
});
