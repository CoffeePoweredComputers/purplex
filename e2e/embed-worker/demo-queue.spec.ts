/**
 * E2E with real Celery workers (not eager): demo work runs only on the demo
 * worker, everyone else's on the default worker.
 *
 * Run by the "embed real workers" job in .github/workflows/e2e.yml, which
 * starts, against a real Redis broker:
 *   - Django on :8000 with DEMO_EMBED_ENABLED=true and CELERY_EAGER=false
 *   - a default worker:  celery -A purplex.celery_simple worker -n default@%h
 *   - a demo worker:     celery -A purplex.celery_simple worker -Q demo -n demo@%h
 * both with the real sandbox image, each logging (-l info) to its own file,
 * named by DEFAULT_WORKER_LOG and DEMO_WORKER_LOG.
 *
 * The Debug-fix pipeline task logs "DEBUG_FIX PIPELINE COMPLETE: task_id=<id>"
 * when it has graded a submission (purplex/problems_app/tasks/pipeline.py),
 * so the log that line appears in names the worker that ran the task. (The
 * project's logging config drops Celery's own "Task ...[id] succeeded".)
 *
 * Only the API is used (no browser): an embed visitor's Debug-fix submission
 * and a normal student's Debug-fix submission.
 */

import { test, expect, APIRequestContext } from '@playwright/test';
import { readFileSync } from 'fs';
import { freshStudent, mockTokenFor } from '../helpers/users';

const API = 'http://localhost:8000';
const TASK_TIMEOUT = 120_000;

const FIXED_SUM_TO_N = [
  'def sum_to_n(n):',
  '    total = 0',
  '    for i in range(1, n + 1):',
  '        total += i',
  '    return total',
].join('\n');

function logPath(name: 'DEMO_WORKER_LOG' | 'DEFAULT_WORKER_LOG'): string {
  const path = process.env[name];
  if (!path) {
    throw new Error(`${name} must name the worker's log file`);
  }
  return path;
}

function readLog(name: 'DEMO_WORKER_LOG' | 'DEFAULT_WORKER_LOG'): string {
  return readFileSync(logPath(name), 'utf-8');
}

/** POST /api/submit/ and return the queued task's id. */
async function submit(
  request: APIRequestContext,
  authorization: string,
  body: Record<string, unknown>,
): Promise<string> {
  const response = await request.post(`${API}/api/submit/`, {
    headers: { Authorization: authorization },
    data: body,
  });
  const data = await response.json();
  expect(response.status(), JSON.stringify(data)).toBe(202);
  expect(data.status).toBe('processing');
  expect(typeof data.task_id).toBe('string');
  return data.task_id as string;
}

/** Wait until the worker behind `ran` has graded the task; the other never saw it. */
async function expectRanOn(
  taskId: string,
  ran: 'DEMO_WORKER_LOG' | 'DEFAULT_WORKER_LOG',
  other: 'DEMO_WORKER_LOG' | 'DEFAULT_WORKER_LOG',
): Promise<void> {
  await expect
    .poll(() => readLog(ran).includes(`DEBUG_FIX PIPELINE COMPLETE: task_id=${taskId},`), {
      timeout: TASK_TIMEOUT,
      intervals: [1_000],
    })
    .toBe(true);
  expect(readLog(other)).not.toContain(taskId);
}

test.describe('Demo queue with real workers', () => {
  test.setTimeout(3 * TASK_TIMEOUT);

  test('the logs belong to the workers they are named after', async () => {
    // Celery's start-up banner names the node and the queues it consumes.
    for (const name of ['DEMO_WORKER_LOG', 'DEFAULT_WORKER_LOG'] as const) {
      await expect.poll(() => readLog(name), { timeout: 60_000 }).toContain('[queues]');
    }
    const demo = readLog('DEMO_WORKER_LOG');
    expect(demo).toMatch(/demo@\S+/);
    expect(demo).toMatch(/\.> demo\s+exchange=demo/);
    expect(demo).not.toMatch(/\.> celery\s/);
    const fallback = readLog('DEFAULT_WORKER_LOG');
    expect(fallback).toMatch(/default@\S+/);
    expect(fallback).toMatch(/\.> celery\s/);
    expect(fallback).not.toMatch(/\.> demo\s/);
  });

  test('an embed visitor\'s Debug-fix submission runs on the demo worker', async ({
    request,
  }) => {
    const session = await request.post(`${API}/api/embed/session/`, {
      data: { public_id: 'e2e-debugfix' },
    });
    expect(session.status()).toBe(201);
    const { token } = await session.json();

    const taskId = await submit(request, `Embed ${token}`, {
      problem_slug: 'e2e-debugfix-1',
      raw_input: FIXED_SUM_TO_N,
    });
    await expectRanOn(taskId, 'DEMO_WORKER_LOG', 'DEFAULT_WORKER_LOG');
  });

  test('a normal student\'s Debug-fix submission runs on the default worker', async ({
    request,
  }) => {
    const student = freshStudent('worker-routing');
    const authorization = `Bearer ${mockTokenFor(student)}`;
    const enroll = await request.post(`${API}/api/courses/enroll/`, {
      headers: { Authorization: authorization },
      data: { course_id: 'CS101-2024' },
    });
    expect([200, 201]).toContain(enroll.status());

    const taskId = await submit(request, authorization, {
      problem_slug: 'e2e-debugfix-1',
      problem_set_slug: 'e2e-code',
      course_id: 'CS101-2024',
      raw_input: FIXED_SUM_TO_N,
    });
    await expectRanOn(taskId, 'DEFAULT_WORKER_LOG', 'DEMO_WORKER_LOG');
  });
});
