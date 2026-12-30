import { defineConfig, devices } from '@playwright/test';

const chromeDesktop = {
  ...devices['Desktop Chrome'],
  viewport: { width: 1440, height: 900 },
};

const firefoxWithoutThirdPartyCookies = {
  ...devices['Desktop Firefox'],
  viewport: { width: 1440, height: 900 },
  launchOptions: {
    firefoxUserPrefs: { 'network.cookie.cookieBehavior': 1 },
  },
};

const safariDesktop = {
  ...devices['Desktop Safari'],
  viewport: { width: 1440, height: 900 },
};

export default defineConfig({
  testDir: './e2e',
  outputDir: './visual-tests/screenshots',

  // No parallel locally — sequential is fine for a screenshot walkthrough
  // CI overrides with --workers=2
  fullyParallel: false,
  workers: 1,

  // No retries — if a page fails to load, we want to know immediately
  retries: 0,

  // API calls through Celery can be slow
  expect: { timeout: 10_000 },

  // HTML reporter for side-by-side review
  reporter: 'html',

  use: {
    baseURL: process.env.PURPLEX_ORIGIN ?? 'http://localhost:5173',
    actionTimeout: 5_000,
    trace: 'retain-on-failure',
    screenshot: 'off', // we take manual screenshots
  },

  projects: [
    {
      name: 'smoke',
      testMatch: /smoke-tests|visual-theme/,
      use: chromeDesktop,
    },
    {
      name: 'auth',
      testDir: './e2e/auth',
      use: chromeDesktop,
    },
    {
      name: 'admin',
      testDir: './e2e/admin',
      use: chromeDesktop,
    },
    {
      name: 'instructor',
      testDir: './e2e/instructor',
      use: chromeDesktop,
    },
    {
      name: 'student',
      testDir: './e2e/student',
      use: chromeDesktop,
    },
    {
      name: 'ui',
      testDir: './e2e/ui',
      use: chromeDesktop,
    },
    {
      name: 'privacy',
      testDir: './e2e/privacy',
      use: chromeDesktop,
    },
    {
      name: 'permissions',
      testDir: './e2e/permissions',
      use: chromeDesktop,
    },
    // Cross-site embed harness (e2e/embed/host.ts): host pages on
    // 127.0.0.1:9000 frame the app on localhost:5173. Chromium and Firefox
    // run per PR; Firefox blocks third-party cookies (cookieBehavior 1) to
    // prove the embed needs none. WebKit is not part of the per-PR run.
    {
      name: 'embed',
      testDir: './e2e/embed',
      use: chromeDesktop,
    },
    {
      name: 'embed-firefox',
      testDir: './e2e/embed',
      use: firefoxWithoutThirdPartyCookies,
    },
    {
      name: 'embed-webkit',
      testDir: './e2e/embed',
      use: safariDesktop,
    },
    // A real PrairieLearn in Docker (e2e/prairielearn/prairielearn.sh) with
    // the example course and the pl-purplex element. Not in the per-PR run:
    // see .github/workflows/prairielearn-e2e.yml.
    {
      name: 'prairielearn',
      testDir: './e2e/prairielearn',
      use: chromeDesktop,
    },
    // A real Canvas in Docker (e2e/canvas/canvas.sh). Local only, in no CI job:
    // its images take 15 minutes and 12 GB. The browsers other than Chromium
    // run the tests tagged @browsers.
    {
      name: 'canvas',
      testDir: './e2e/canvas',
      use: chromeDesktop,
    },
    {
      name: 'canvas-firefox',
      testDir: './e2e/canvas',
      grep: /@browsers/,
      use: firefoxWithoutThirdPartyCookies,
    },
    {
      name: 'canvas-webkit',
      testDir: './e2e/canvas',
      grep: /@browsers/,
      use: safariDesktop,
    },
    // Real Celery workers, not eager: the "embed real workers" CI job only.
    {
      name: 'embed-worker',
      testDir: './e2e/embed-worker',
    },
  ],

  // No webServer — start services manually via ./start.sh
});
