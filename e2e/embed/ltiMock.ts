import { expect, Frame, Page } from '@playwright/test';
import { embedIframe } from './host';

/** The course page of the mock LTI platform (e2e/embed/ltiPlatform.ts). */
export const COURSE_ORIGIN = 'http://127.0.0.1:9002';

export interface LaunchOptions {
  /** Who opens the assignment; each value is another person. */
  user: string;
  role?: 'learner' | 'instructor';
  /** Sent only when given, as when an administrator allows it. */
  name?: string;
  email?: string;
  /** The assignment; by default one per embed. */
  link?: string;
  /** Whether the platform has LTI Platform Storage; "late": its frame loads
   *  after the tool's page. */
  storage?: 'yes' | 'late' | 'no';
  /** What is wrong with the launch; "other-browser": the login was started in
   *  another browser; "replay": this user's previous launch, sent again. */
  fault?:
    | 'aud'
    | 'deployment'
    | 'expired'
    | 'nonce'
    | 'other-browser'
    | 'replay'
    | 'signature'
    | 'state';
  /** Show the embed's address itself, without a launch. */
  direct?: boolean;
}

/** A person no other test uses. */
export function newUser(name = 'student'): string {
  return `${name}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

/** Open the course page of embed `publicId`; the frame Purplex is in. */
export async function openCourse(
  page: Page,
  publicId: string,
  options: LaunchOptions,
): Promise<Frame> {
  const { direct, ...launch } = options;
  const query = new URLSearchParams({ embed: publicId, ...launch, ...(direct ? { direct: '1' } : {}) });
  await page.goto(`${COURSE_ORIGIN}/course?${query}`);
  const frame = await (await embedIframe(page).elementHandle())?.contentFrame();
  if (!frame) {
    throw new Error('openCourse: the course page has no embed iframe');
  }
  return frame;
}

/** The research question is asked (and refused); the problem then shows. */
export async function answerConsent(frame: Frame): Promise<void> {
  await expect(frame.locator('input[name="research_use"]')).toBeVisible({ timeout: 15_000 });
  await frame.getByRole('button', { name: 'Continue' }).click();
  await expectProblem(frame);
}

export async function expectProblem(frame: Frame): Promise<void> {
  await expect(frame.locator('.embed-problem')).toBeVisible({ timeout: 15_000 });
}

/** Subjects of the messages the course page got from Purplex's frame. */
export async function receivedSubjects(page: Page): Promise<string[]> {
  return page.evaluate(
    () => (window as unknown as { __host: { subjects: string[] } }).__host.subjects,
  );
}

/** What the platform was sent for one person, and what its gradebook shows,
 *  by assignment (LaunchOptions.link). */
export interface Scores {
  received: { link: string; status: number; body: Record<string, unknown> }[];
  gradebook: Record<string, { score: number; attempts: number; submittedAt: string }>;
}

export async function scoresOf(user: string): Promise<Scores> {
  const response = await fetch(`${COURSE_ORIGIN}/test/scores?${new URLSearchParams({ user })}`);
  return (await response.json()) as Scores;
}

/** Have the platform refuse the next `times` scores of `user`. */
export async function refuseScores(user: string, status: number, times: number): Promise<void> {
  const query = new URLSearchParams({ user, status: String(status), times: String(times) });
  await fetch(`${COURSE_ORIGIN}/test/refuse?${query}`);
}
