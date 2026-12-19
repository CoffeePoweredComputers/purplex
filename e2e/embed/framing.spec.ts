/**
 * E2E: only /embed/ may be framed by another site; the app's pages may not.
 *
 * A page on the host server (http://127.0.0.1:9000) frames Purplex pages
 * served by Django. Django sends X-Frame-Options on every response except
 * /embed/<public_id>/ (SAMEORIGIN in development, DENY in production), so
 * the browser must refuse to show them in a cross-site iframe.
 *
 * The SPA routes (/, /login) are served by the Vite dev server in this
 * stack, which sends no framing headers; in production Django serves them
 * (purplex/urls.py serve_vue_app) behind the same middleware. So the pages
 * are framed from Django directly: / and the Django admin login.
 */

import { test, expect, Frame, Page } from '@playwright/test';
import { APP_ORIGIN, EMBEDS, expectFrameBlocked, frameIsBlocked, HOST_ORIGIN } from './host';

const DJANGO_ORIGIN = 'http://localhost:8000';

/** Add an iframe of `url` to the host page; resolve with its Frame after load. */
async function frameOnHost(page: Page, url: string): Promise<Frame> {
  await page.goto(`${HOST_ORIGIN}/index.html`);
  await page.evaluate(
    (src) =>
      new Promise<void>((resolve) => {
        const frame = document.createElement('iframe');
        frame.id = 'framed';
        frame.addEventListener('load', () => resolve(), { once: true });
        frame.src = src;
        document.body.appendChild(frame);
      }),
    url,
  );
  const frame = await (await page.locator('iframe#framed').elementHandle())?.contentFrame();
  if (!frame) {
    throw new Error(`frameOnHost: no frame for ${url}`);
  }
  return frame;
}

test.describe('Framing by another site', () => {
  for (const { path, marker } of [
    { path: '/', marker: 'Purplex Development Server' },
    { path: '/django-admin/login/', marker: 'Django administration' },
  ]) {
    test(`${path} refuses to be framed`, async ({ page, request }) => {
      const url = `${DJANGO_ORIGIN}${path}`;

      // The page exists and says so in its headers ...
      const response = await request.get(url);
      expect(response.ok()).toBe(true);
      expect(await response.text()).toContain(marker);
      expect(response.headers()['x-frame-options']).toMatch(/^(DENY|SAMEORIGIN)$/i);

      // ... and the browser refuses to show it inside the foreign page. The
      // refused frame is only looked at from outside (see frameIsBlocked).
      const frame = await frameOnHost(page, url);
      await expectFrameBlocked(frame);
    });
  }

  test('/embed/<public_id>/ may be framed', async ({ page, request }) => {
    const url = `${APP_ORIGIN}/embed/${EMBEDS.eipl}/`;

    const response = await request.get(url);
    expect(response.ok()).toBe(true);
    expect(response.headers()['x-frame-options']).toBeUndefined();
    expect(response.headers()['content-security-policy']).toContain('frame-ancestors');

    const frame = await frameOnHost(page, url);
    expect(frameIsBlocked(frame)).toBe(false);
    await expect(frame.getByRole('button', { name: 'Start' })).toBeVisible({ timeout: 15_000 });
  });
});
