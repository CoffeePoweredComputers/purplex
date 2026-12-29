/**
 * E2E with real Celery workers (not eager): the grade of an LTI embed is sent
 * to the course site by the default worker, under gevent and over HTTP.
 *
 * Run like demo-queue.spec.ts, with in addition, for Django and the default
 * worker, LTI_EMBED_ENABLED=true, LTI_ALLOW_HTTP_PLATFORMS=true,
 * LTI_TOOL_BASE_URL=http://localhost:8000 and an LTI_TOOL_PRIVATE_KEY, and with
 * the mock platform told where Purplex is:
 * LTI_MOCK_APP_ORIGIN=http://localhost:8000 node e2e/embed/ltiPlatform.ts
 *
 * Only the API is used (no browser), so the test itself follows the forms a
 * browser would post during a launch.
 */

import { type APIRequestContext, expect, test } from '@playwright/test';
import { readFileSync } from 'fs';
import { COURSE_ORIGIN, newUser, scoresOf } from '../embed/ltiMock';

const API = 'http://localhost:8000';
const EMBED = 'e2e-lti-debugfix';
const TASK_TIMEOUT = 120_000;

const FIXED_SUM_TO_N = [
  'def sum_to_n(n):',
  '    total = 0',
  '    for i in range(1, n + 1):',
  '        total += i',
  '    return total',
].join('\n');

const unescapeHtml = (text: string) =>
  text
    .replace(/&#x([0-9a-f]+);/gi, (_, code: string) => String.fromCharCode(parseInt(code, 16)))
    .replace(/&#(\d+);/g, (_, code: string) => String.fromCharCode(Number(code)))
    .replaceAll('&quot;', '"')
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&amp;', '&');

/** The hidden fields of the form in a page of the mock platform. */
function formFields(html: string): Record<string, string> {
  const fields = html.matchAll(/<input type="hidden" name="([^"]+)" value="([^"]*)">/g);
  return Object.fromEntries([...fields].map(([, name, value]) => [name, unescapeHtml(value)]));
}

/** Launch the embed as `user`; the visitor's Authorization header. */
async function launch(request: APIRequestContext, user: string): Promise<string> {
  const course = await request.get(`${COURSE_ORIGIN}/course`, { params: { embed: EMBED, user } });
  const login = await request.post(`${API}/embed/lti/login/`, {
    form: formFields(await course.text()),
  });
  expect(login.status()).toBe(200);
  const address = /data-authorize-url="([^"]+)"/.exec(await login.text())?.[1] ?? '';
  const authorized = await request.get(unescapeHtml(address));
  expect(authorized.status(), await authorized.text()).toBe(200);
  const answer = formFields(await authorized.text());
  const launched = await request.post(`${API}/embed/lti/launch/`, { form: answer, maxRedirects: 0 });
  expect(launched.status()).toBe(303);
  const fragment = new URL(launched.headers().location, API).hash.slice(1);
  const session = await request.post(`${API}/api/embed/session/`, {
    data: {
      public_id: EMBED,
      launch: new URLSearchParams(fragment).get('lti'),
      state: answer.state,
    },
  });
  expect(session.status(), await session.text()).toBe(201);
  return `Embed ${(await session.json()).token}`;
}

test('a graded submission arrives in the course site', async ({ request }) => {
  test.setTimeout(2 * TASK_TIMEOUT);
  const user = newUser('worker');
  const headers = { Authorization: await launch(request, user) };
  const submitted = await request.post(`${API}/api/submit/`, {
    headers,
    data: { problem_slug: 'e2e-debugfix-1', raw_input: FIXED_SUM_TO_N },
  });
  expect(submitted.status(), await submitted.text()).toBe(202);

  await expect
    .poll(async () => (await scoresOf(user)).gradebook[EMBED]?.score, {
      timeout: TASK_TIMEOUT,
      intervals: [1_000],
    })
    .toBe(100);
  expect((await scoresOf(user)).received).toHaveLength(1);

  await expect
    .poll(async () => {
      const grade = await request.get(`${API}/api/embed/lti/grade/`, { headers });
      return grade.json();
    })
    .toEqual({ state: 'sent', score: 100 });

  // Sent by the default worker, not inside the web request.
  const sent = /LTI grade sent: grade=\d+ registration=\d+ score=100/;
  expect(readFileSync(process.env.DEFAULT_WORKER_LOG ?? '', 'utf-8')).toMatch(sent);
  expect(readFileSync(process.env.DEMO_WORKER_LOG ?? '', 'utf-8')).not.toMatch(sent);
});
