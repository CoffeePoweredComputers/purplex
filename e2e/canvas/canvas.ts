import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { type Browser, expect, type Frame, type Page } from '@playwright/test';

/**
 * The local Canvas (canvas.sh) for canvas.spec.ts: its REST API, as an
 * administrator, and its pages, as a student or the teacher.
 */

const STATE_DIR =
  process.env.CANVAS_STATE_DIR ??
  join(process.env.CANVAS_HOME ?? join(homedir(), '.cache/purplex-canvas'), 'state');
const WEB_CONTAINER = 'purplex-canvas-web-1';
/** Django itself: Vite does not serve its admin. */
const DJANGO = process.env.PURPLEX_DJANGO_URL ?? 'http://localhost:8000';

export interface Person {
  id: number;
  login: string;
  password: string;
}

/** What `canvas.sh provision` made. */
interface Provision {
  canvas_url: string;
  purplex_url: string;
  registration_id: number;
  client_id: string;
  deployment_id: string;
  course_id: number;
  assignments: Record<string, number>;
  users: Record<string, Person>;
}

function readState(name: string): string {
  try {
    return readFileSync(join(STATE_DIR, name), 'utf-8');
  } catch (error) {
    throw new Error(`Run e2e/canvas/canvas.sh provision first (${String(error)})`);
  }
}

let provisioned: Provision | undefined;
export function provision(): Provision {
  provisioned ??= JSON.parse(readState('provision.json')) as Provision;
  return provisioned;
}

let adminToken: string | undefined;
function token(): string {
  adminToken ??= /^CANVAS_ADMIN_TOKEN=(.+)$/m.exec(readState('canvas.env'))?.[1];
  if (!adminToken) {
    throw new Error('Run e2e/canvas/canvas.sh token first');
  }
  return adminToken;
}

// ─── REST ──────────────────────────────────────────────────────────

/** Canvas's REST API. Node's fetch, not Playwright's: a trace would keep the
 *  token. */
export async function canvasApi<T = Record<string, unknown>>(
  method: 'GET' | 'POST' | 'PUT' | 'DELETE',
  path: string,
  body?: unknown,
): Promise<T> {
  const response = await fetch(`${provision().canvas_url}/api/v1${path}`, {
    method,
    headers: { Authorization: `Bearer ${token()}`, 'Content-Type': 'application/json' },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    throw new Error(`${method} ${path}: ${response.status} ${(await response.text()).slice(0, 500)}`);
  }
  return (await response.json()) as T;
}

const course = () => `/courses/${provision().course_id}`;

/** A student of the course whom no other test uses. */
export async function newStudent(): Promise<Person> {
  const login = `student-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@canvas.invalid`;
  const password = crypto.randomUUID();
  const { id } = await canvasApi<{ id: number }>('POST', '/accounts/1/users', {
    user: { name: 'E2E student', skip_registration: true, terms_of_use: true },
    pseudonym: { unique_id: login, password },
  });
  await canvasApi('POST', `${course()}/enrollments`, {
    enrollment: {
      user_id: id,
      type: 'StudentEnrollment',
      enrollment_state: 'active',
      notify: false,
    },
  });
  return { id, login, password };
}

/** The provisioned assignment of an embed (worth 10 points). */
export function assignmentOf(embed: string): number {
  return provision().assignments[embed];
}

/** Another assignment for `embed`, for a test that changes it. */
export function newAssignment(
  embed: string,
  settings: Record<string, unknown> = {},
): Promise<number> {
  return newAssignmentAt(`${provision().purplex_url}/embed/${embed}/`, settings);
}

/** An assignment with `address` pasted as its External Tool URL. */
export async function newAssignmentAt(
  address: string,
  settings: Record<string, unknown> = {},
): Promise<number> {
  const { id } = await canvasApi<{ id: number }>('POST', `${course()}/assignments`, {
    assignment: {
      name: `Purplex, one test only (${new URL(address).pathname.split('/')[2]})`,
      points_possible: 10,
      submission_types: ['external_tool'],
      external_tool_tag_attributes: {
        url: address,
        new_tab: false,
      },
      published: true,
      ...settings,
    },
  });
  return id;
}

export async function setPublished(assignment: number, published: boolean): Promise<void> {
  await canvasApi('PUT', `${course()}/assignments/${assignment}`, { assignment: { published } });
}

/** Switch Purplex's developer key on or off, as an administrator would. */
export async function setDeveloperKey(state: 'on' | 'off'): Promise<void> {
  await canvasApi('PUT', `/accounts/1/lti_registrations/${provision().registration_id}`, {
    workflow_state: state,
  });
}

/** What Canvas's gradebook has for one student in one assignment. */
export interface GradebookEntry {
  score: number | null;
  attempt: number | null;
  late: boolean;
  submitted_at: string | null;
}

export async function gradebook(student: Person, assignment: number): Promise<GradebookEntry> {
  const { score, attempt, late, submitted_at } = await canvasApi<GradebookEntry>(
    'GET',
    `${course()}/assignments/${assignment}/submissions/${student.id}`,
  );
  return { score, attempt, late, submitted_at };
}

/** Wait until the gradebook shows `score` points. */
export async function expectPoints(
  student: Person,
  assignment: number,
  score: number,
  timeout = 20_000,
): Promise<GradebookEntry> {
  await expect
    .poll(async () => (await gradebook(student, assignment)).score, {
      timeout,
      message: 'points in the gradebook of Canvas',
    })
    .toBe(score);
  return gradebook(student, assignment);
}

/** The people Canvas has a submission of for an assignment. */
export async function studentsWithSubmissions(assignment: number): Promise<number[]> {
  const people: number[] = [];
  // Canvas gives 100 at most, and every run of the tests adds students.
  for (let page = 1; ; page++) {
    const submissions = await canvasApi<{ user_id: number; attempt: number | null }[]>(
      'GET',
      `${course()}/assignments/${assignment}/submissions?per_page=100&page=${page}`,
    );
    people.push(
      ...submissions.filter(({ attempt }) => attempt !== null).map(({ user_id }) => user_id),
    );
    if (submissions.length < 100) {
      return people;
    }
  }
}

// ─── Pages ─────────────────────────────────────────────────────────

const isLocal = (url: URL) => ['127.0.0.1', 'localhost'].includes(url.hostname);

/** Sign in to Canvas. Whatever its pages want from other hosts (avatars from
 *  canvas.instructure.com) is refused: a test leaves this machine alone. */
export async function signIn(page: Page, person: Person): Promise<void> {
  await page.context().route(
    (url) => url.protocol.startsWith('http') && !isLocal(url),
    (route) => route.abort(),
  );
  await page.goto(`${provision().canvas_url}/login/canvas`);
  await page.locator('input[name="pseudonym_session[unique_id]"]').fill(person.login);
  await page.locator('input[name="pseudonym_session[password]"]').fill(person.password);
  await page.locator('input[name="pseudonym_session[password]"]').press('Enter');
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 60_000 });
}

export function toolIframe(page: Page) {
  return page.locator('iframe.tool_launch');
}

/** The frame Purplex is in on an assignment's page. */
export async function toolFrame(page: Page): Promise<Frame> {
  // Canvas in development mode compiles a page the first time it is asked.
  const element = await toolIframe(page).elementHandle({ timeout: 60_000 });
  const frame = await element?.contentFrame();
  if (!frame) {
    throw new Error('toolFrame: the assignment page has no tool in it');
  }
  return frame;
}

export interface Opened {
  frame: Frame;
  /** The ID Canvas gives the tool for this person (`sub` in the id_token). */
  sub: string;
}

/** Open an assignment's page, which launches Purplex in it. */
export async function openAssignment(page: Page, assignment: number): Promise<Opened> {
  const launch = page.waitForRequest((request) => request.url().includes('/embed/lti/launch/'), {
    timeout: 60_000,
  });
  await page.goto(`${provision().canvas_url}${course()}/assignments/${assignment}`);
  const idToken = new URLSearchParams((await launch).postData() ?? '').get('id_token') ?? '';
  const claims = Buffer.from(idToken.split('.')[1], 'base64url').toString();
  return { frame: await toolFrame(page), sub: (JSON.parse(claims) as { sub: string }).sub };
}

// ─── Purplex's admin ───────────────────────────────────────────────

/** Purplex's admin, signed in as the admin of create_test_users, in a browser
 *  context of its own. */
export async function openPurplexAdmin(browser: Browser): Promise<Page> {
  const page = await (await browser.newContext({ baseURL: DJANGO })).newPage();
  await page.goto('/django-admin/login/?next=/django-admin/');
  await page.locator('#id_username').fill('admin');
  await page.locator('#id_password').fill('testpass123'); // pragma: allowlist secret
  await page.locator('input[type="submit"]').click();
  await expect(page.locator('#user-tools')).toBeVisible();
  return page;
}

/** What a list of the admin shows with a filter: `q=<sub>` for one person. */
export async function adminRows(admin: Page, list: 'ltiaccount' | 'ltigrade', filter: string) {
  await admin.goto(`/django-admin/embed/${list}/?${filter}`);
  await expect(admin.locator('#changelist')).toBeVisible();
  return admin.locator('#result_list tbody tr');
}

// ─── Outages ───────────────────────────────────────────────────────

/** Run `work` while Canvas's web server hangs: it takes connections and
 *  answers nothing. */
export async function whilePaused(work: () => Promise<void>): Promise<void> {
  execFileSync('docker', ['pause', WEB_CONTAINER]);
  try {
    await work();
  } finally {
    execFileSync('docker', ['unpause', WEB_CONTAINER]);
  }
}
