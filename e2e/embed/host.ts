import { expect, Frame, Page } from '@playwright/test';

/**
 * Cross-site embed harness.
 *
 * Purplex runs on APP_ORIGIN (the Vite dev server, which proxies /embed/ and
 * /api/ to Django); the host pages in e2e/embed/host/ are served on
 * HOST_ORIGIN by a plain static server:
 *
 *   python -m http.server 9000 --bind 127.0.0.1 --directory e2e/embed/host
 *
 * localhost and 127.0.0.1 are different sites, so the browser applies its
 * third-party rules (cookies, storage partitioning) to the embed iframe.
 *
 * A host profile is one page in e2e/embed/host/ named <profile>.html that
 * takes ?embed=<public_id>&app=<origin>, frames /embed/<public_id>/ in an
 * iframe with id "purplex-embed", and records what it receives in
 * window.__host. Add a profile by adding its page and its name below.
 *
 * Profiles: "demo" (the documented snippet with embed.js), "splice-mock"
 * (a SPLICE consumer: answers getState, stores reportScoreAndState and
 * replays it on reload; no embed.js) and "pl-mock" (a PrairieLearn question
 * page: hands the embed a signed launch, records score tokens).
 */
export const APP_ORIGIN = 'http://localhost:5173';
export const HOST_ORIGIN = 'http://127.0.0.1:9000';

export type HostProfile = 'demo' | 'splice-mock' | 'pl-mock';

/** Embeds seeded by `python manage.py seed_e2e_embeds` (public ids). */
export const EMBEDS = {
  eipl: 'e2e-eipl',
  debugfix: 'e2e-debugfix',
  cDebugfix: 'e2e-c-debugfix',
  probeable: 'e2e-probeable',
  probeableSpec: 'e2e-probeable-spec',
  probeableRefill: 'e2e-probeable-refill',
  probeableReminder: 'e2e-probeable-reminder',
  refute: 'e2e-refute',
  javaProbeable: 'e2e-java-probeable',
  cRefute: 'e2e-c-refute',
  inactive: 'e2e-inactive',
  mcq: 'e2e-mcq',
  javaPrompt: 'e2e-java-prompt',
  // SPLICE-mode embeds (anonymous like the demo; may be framed over http).
  spliceDebugfix: 'e2e-splice-debugfix',
  spliceMcq: 'e2e-splice-mcq',
  // PrairieLearn-mode embeds (identified; framed only by the pl-mock origin).
  plDebugfix: 'e2e-pl-debugfix',
  plEipl: 'e2e-pl-eipl',
  // LTI-mode embeds (identified; framed only by the mock platform's course
  // page, e2e/embed/ltiPlatform.ts).
  ltiDebugfix: 'e2e-lti-debugfix',
  ltiEipl: 'e2e-lti-eipl',
  ltiMcq: 'e2e-lti-mcq',
} as const;

/** The embed's default frame height (purplex/client/src/embed/embedLayout.ts). */
export const DEFAULT_FRAME_HEIGHT = 560;

/** Detail of a `purplex:score` event as embed.js dispatches it. */
export interface HostScore {
  score: number;
  state: Record<string, unknown>;
  score_token?: string;
}

export interface HostRecord {
  scores: HostScore[];
  subjects: string[];
  loads: number;
  /** pl-mock only: launches handed to the iframe. */
  launches?: number;
  /** splice-mock only (e2e/embed/host/splice-mock.html). */
  getStateRequests?: Array<Record<string, unknown>>;
  replies?: Array<Record<string, unknown>>;
  messages?: Array<Record<string, unknown>>;
}

/** How the host page frames the embed (see e2e/embed/host/demo.html). */
export interface HostOptions {
  /** splice-mock: hold the getState reply until window.__releaseGetState(). */
  hold?: boolean;
  /** Query string for the embed address, e.g. "theme=light". */
  query?: string;
  /** A height the host sets on the iframe itself, in px. */
  frameHeight?: number;
  /** The iframe's width in px (default: the page width). */
  frameWidth?: number;
  /** pl-mock: the signed launch, passed in the URL fragment (never sent). */
  launch?: string;
}

/** URL of a host profile page framing embed `publicId`. */
export function hostUrl(profile: HostProfile, publicId: string, options: HostOptions = {}): string {
  const query = new URLSearchParams({ embed: publicId, app: APP_ORIGIN });
  if (options.query) {
    query.set('query', options.query);
  }
  if (options.frameHeight) {
    query.set('frameHeight', String(options.frameHeight));
  }
  if (options.frameWidth) {
    query.set('frameWidth', String(options.frameWidth));
  }
  if (options.hold) {
    query.set('hold', '1');
  }
  const fragment = options.launch ? `#${new URLSearchParams({ launch: options.launch })}` : '';
  return `${HOST_ORIGIN}/${profile}.html?${query}${fragment}`;
}

/** The embed iframe element on the host page. */
export function embedIframe(page: Page) {
  return page.locator('iframe#purplex-embed');
}

/**
 * Open host `profile` framing embed `publicId` and return the iframe's Frame
 * once the iframe has fired its load event (as the host page sees it, which
 * also happens when the browser refuses to frame the page).
 */
export async function openHost(
  page: Page,
  profile: HostProfile,
  publicId: string,
  options: HostOptions = {},
): Promise<Frame> {
  await page.goto(hostUrl(profile, publicId, options));
  expect(new URL(page.url()).origin).toBe(HOST_ORIGIN);
  await expect.poll(async () => (await hostRecord(page)).loads, { timeout: 15_000 }).toBe(1);
  const frame = await (await embedIframe(page).elementHandle())?.contentFrame();
  if (!frame) {
    throw new Error('openHost: the host page has no embed iframe');
  }
  return frame;
}

/** Press Start on the notice and wait for the problem's submit button. */
export async function startEmbed(frame: Frame): Promise<void> {
  await expect(frame.getByRole('heading', { name: 'Before you start' })).toBeVisible({
    timeout: 15_000,
  });
  await frame.getByRole('button', { name: 'Start' }).click();
  await expect(frame.locator('.embed-problem')).toBeVisible({ timeout: 15_000 });
  // Refute offers its Submit only once a counterexample was found: there the
  // Test button is what shows the problem is ready.
  await expect(frame.locator('#submitButton, .refute-input .test-btn')).toBeVisible();
}

/** What the host page has recorded so far. */
export async function hostRecord(page: Page): Promise<HostRecord> {
  return page.evaluate(() => (window as unknown as { __host: HostRecord }).__host);
}

/** Wait for the n-th `purplex:score` event on the host page and return it. */
export async function waitForScore(page: Page, count = 1, timeout = 60_000): Promise<HostScore> {
  await expect
    .poll(async () => (await hostRecord(page)).scores.length, { timeout })
    .toBeGreaterThanOrEqual(count);
  return (await hostRecord(page)).scores[count - 1];
}

/** Current pixel height of the embed iframe on the host page. */
export async function iframeHeight(page: Page): Promise<number> {
  return embedIframe(page).evaluate((el) => el.getBoundingClientRect().height);
}

/**
 * Whether the browser refused to show the framed document (X-Frame-Options,
 * CSP frame-ancestors), judged from the frame's URL as the browser reports
 * it, without running anything in the frame: a refused frame has no script
 * context Playwright can rely on (Firefox on the GitHub runner never gives
 * one, and any locator on it waits until the test times out).
 *
 * Chromium puts its error page at chrome-error://chromewebdata/; Firefox
 * reports an empty URL. A frame that never navigated stays on about:blank,
 * which shows nothing either.
 */
export function frameIsBlocked(frame: Frame): boolean {
  const url = frame.url();
  return url === '' || url.startsWith('chrome-error:') || url.startsWith('about:');
}

/** Assert the browser refused to show the framed document. */
export async function expectFrameBlocked(frame: Frame): Promise<void> {
  await expect
    .poll(() => (frameIsBlocked(frame) ? 'blocked' : frame.url()), { timeout: 10_000 })
    .toBe('blocked');
}
