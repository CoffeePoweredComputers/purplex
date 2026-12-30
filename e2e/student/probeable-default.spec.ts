/**
 * E2E Tests: the default question a probeable problem's box starts with (#170).
 *
 *   - An instructor types one in the editor; a student finds it in the box,
 *     asks it for free, and finds the box empty when they come back.
 *   - Without one, the box starts with the first sample test case
 *     (e2e-probeable-timed, p=0 of e2e-probeable: add(1, 2)).
 *   - It never mixes with what a student enters while the page still loads.
 */

import { test, expect, Page } from '@playwright/test';
import { apiAs } from '../helpers/api';
import { fillCall, openTab } from '../helpers/authoring';
import { cleanupProblem, cleanupProblemSet, goToEditProblem, uniqueTitle } from '../helpers/instructor';
import { navigateAs } from '../helpers/navigation';
import { holdProbeHistory } from '../helpers/probe';
import { probe } from '../helpers/selectors';
import { enrollUser, freshStudent, injectUser } from '../helpers/users';

function recordProbes(page: Page): unknown[] {
  const bodies: unknown[] = [];
  page.on('request', (req) => {
    if (req.method() === 'POST' && new URL(req.url()).pathname.endsWith('/probe/')) {
      bodies.push(req.postDataJSON().input);
    }
  });
  return bodies;
}

test('an instructor sets the default question and a student starts with it', async ({
  page,
  browser,
}) => {
  test.setTimeout(90_000);
  await navigateAs(page, 'instructor', '/instructor/problems');

  const created = await apiAs(page, 'instructor', 'POST', '/api/instructor/problems/', {
    problem_type: 'probeable_code',
    title: uniqueTitle('E2E Default Question'),
    description: 'Join the words.',
    function_signature: 'def joined(words: list[str], sep: str) -> str',
    function_name: 'joined',
    reference_solution: 'def joined(words, sep):\n    return sep.join(words)',
    probe_mode: 'timed',
    max_probes: 2,
    refill_seconds: 600,
    test_cases: [
      { inputs: [['x', 'y'], '-'], expected_output: 'x-y', is_sample: true, is_hidden: false },
    ],
  });
  expect(created.status, JSON.stringify(created.data)).toBe(201);
  const slug: string = created.data.slug;
  let setSlug = '';

  try {
    // Author
    await goToEditProblem(page, slug);
    await openTab(page, 'probes');
    const words = page.getByTestId('default-probe-0');
    const sep = page.getByTestId('default-probe-1');
    await expect(words).toHaveValue('');
    await expect(page.getByTestId('default-probe-note')).toContainText(`joined(['x', 'y'], "-")`);
    await fillCall(page, 'default-probe', ['["a", 5]', '"+"']);
    await expect(words).toHaveAttribute('aria-invalid', 'true');
    await fillCall(page, 'default-probe', ['["a", "b"]']);
    await expect(words).not.toHaveAttribute('aria-invalid', 'true');
    const saved = page.waitForResponse(
      (resp) => resp.url().includes(`/api/instructor/problems/${slug}/`) && resp.request().method() === 'PUT',
    );
    await page.getByRole('button', { name: /save/i }).click();
    expect((await saved).status()).toBe(200);
    await goToEditProblem(page, slug);
    await openTab(page, 'probes');
    await expect(words).toHaveValue(`['a', 'b']`);
    await expect(sep).toHaveValue('"+"');

    const set = await apiAs(page, 'instructor', 'POST', '/api/instructor/problem-sets/', {
      title: uniqueTitle('E2E Default Question Set'),
      is_public: true,
    });
    expect(set.status, JSON.stringify(set.data)).toBe(201);
    setSlug = set.data.slug;
    const added = await apiAs(page, 'instructor', 'PUT', `/api/instructor/problem-sets/${setSlug}/`, {
      problem_slugs: [slug],
    });
    expect(added.status, JSON.stringify(added.data)).toBe(200);

    // Student
    const context = await browser.newContext();
    const studentPage = await context.newPage();
    const asked = recordProbes(studentPage);
    await injectUser(studentPage, freshStudent('default-question'));
    await studentPage.goto(`/problem-set/${setSlug}`, { waitUntil: 'networkidle' });
    await expect(studentPage.locator(probe.argsLine)).toHaveText(`['a', 'b'], "+"`);
    await expect(studentPage.locator(probe.result)).toHaveText('?');
    await expect(studentPage.locator(probe.hint)).toHaveText('This starting question is free.');
    expect(asked).toEqual([]);

    await studentPage.locator(probe.button).click();
    await expect(studentPage.locator(probe.result)).toHaveText('"a+b"', { timeout: 20_000 });
    expect(asked).toEqual([{ words: ['a', 'b'], sep: '+' }]);
    await expect(studentPage.locator(probe.hint)).toHaveCount(0);

    // Both questions are still there, and the next visit starts empty
    await studentPage.locator(probe.argsLine).fill('["c"], "+"');
    await expect(studentPage.locator(probe.badge)).toHaveText('· 2 left');
    await studentPage.reload({ waitUntil: 'networkidle' });
    await expect(studentPage.locator(probe.historyButton)).toHaveText('History (1)');
    await expect(studentPage.locator(probe.argsLine)).toHaveText('');
    await context.close();
  } finally {
    if (setSlug) {
      await cleanupProblemSet(page, setSlug);
    }
    await cleanupProblem(page, slug);
  }
});

test('without one, the box starts with the first sample test case', async ({ page }) => {
  const asked = recordProbes(page);
  const user = freshStudent('sample-question');
  await injectUser(page, user);
  await enrollUser(page, user);
  await page.goto('/courses/CS101-2024/problem-set/e2e-probeable?p=0', { waitUntil: 'networkidle' });
  await expect(page.locator(probe.argsLine)).toHaveText('1, 2');
  await expect(page.locator(probe.result)).toHaveText('?');
  expect(asked).toEqual([]);
});

for (const { when, before, after } of [
  { when: 'has only clicked into the box', before: '', after: '1, 4' },
  { when: 'is typing', before: '1, ', after: '4' },
]) {
  test(`the default question stays out when the student ${when} before it arrives (#330)`, async ({
    page,
  }) => {
    const release = await holdProbeHistory(page);
    const user = freshStudent('default-race');
    await injectUser(page, user);
    await enrollUser(page, user);
    await page.goto('/courses/CS101-2024/problem-set/e2e-probeable?p=0');
    const line = page.locator(probe.argsLine);
    await line.click();
    await page.keyboard.type(before);

    await release();
    await page.keyboard.type(after);
    await expect(line).toHaveJSProperty('textContent', '1, 4');
  });
}
