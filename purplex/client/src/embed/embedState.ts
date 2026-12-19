/**
 * The state the embed hands a SPLICE host to keep, and how it is restored.
 *
 * After every graded submission the embed sends `SPLICE.reportScoreAndState`
 * with this state; a SPLICE host stores it per student and activity and
 * replays it in its `SPLICE.getState.response` the next time the page loads
 * (https://cssplice.org/slcp/iframe-protocol-specification.html). The embed
 * then puts the visitor's last submitted answer back in the answer input.
 *
 * Version 1, a flat object of at most a few KB:
 *
 *   { v: 1, problem: <slug>, problem_type, is_correct, completion_status,
 *     answer: <the visitor's submitted answer> | null }
 *
 * It holds only what the visitor typed or picked and the summary of the
 * grade they were shown: no token, no test data, no expected output, no
 * feedback, no reference solution, no correct option. `answer` is null for
 * Refute (whose input is a counterexample the visitor must re-test in the
 * page, so there is nothing to put back) and for an answer longer than
 * MAX_STATE_ANSWER_BYTES.
 *
 * A host's state is untrusted input: it is used only when it is a version 1
 * state for this very problem and type, and only to fill the answer input
 * (never to show a score or feedback).
 */
import type { ActivityProblem } from '@/components/activities/types'
import type { EmbedBridgeState } from '@/composables/useEmbedBridge'

export const EMBED_STATE_VERSION = 1

/** Same limit the API puts on a demo answer (DEMO_MAX_INPUT_BYTES default). */
export const MAX_STATE_ANSWER_BYTES = 4096

/** Types whose answer input can take a stored answer back. */
const RESTORABLE_TYPES: readonly string[] = [
  'eipl',
  'prompt',
  'debug_fix',
  'probeable_code',
  'probeable_spec',
  'mcq',
]

function byteLength(text: string): number {
  return new TextEncoder().encode(text).length
}

function storableAnswer(problemType: string, answer: string): string | null {
  if (!RESTORABLE_TYPES.includes(problemType) || answer === '') {
    return null
  }
  return byteLength(answer) <= MAX_STATE_ANSWER_BYTES ? answer : null
}

/** The state reported with the score of a graded submission. */
export function buildEmbedState(
  problem: Pick<ActivityProblem, 'slug' | 'problem_type'>,
  graded: { is_correct?: boolean; completion_status?: string | null },
  answer: string
): EmbedBridgeState {
  return {
    v: EMBED_STATE_VERSION,
    problem: problem.slug,
    problem_type: problem.problem_type,
    is_correct: Boolean(graded.is_correct),
    completion_status: graded.completion_status ?? null,
    answer: storableAnswer(problem.problem_type, answer),
  }
}

function asObject(state: unknown): Record<string, unknown> | null {
  let value = state
  // Some hosts keep the state as a JSON string and hand it back as one.
  if (typeof value === 'string') {
    try {
      value = JSON.parse(value)
    } catch {
      return null
    }
  }
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

/**
 * The answer to put back from a host's stored state, or null when the state
 * is missing, of another version, problem or type, or carries no answer.
 */
export function restorableAnswer(
  state: unknown,
  problem: Pick<ActivityProblem, 'slug' | 'problem_type'>
): string | null {
  const stored = asObject(state)
  if (
    stored === null ||
    stored.v !== EMBED_STATE_VERSION ||
    stored.problem !== problem.slug ||
    stored.problem_type !== problem.problem_type ||
    typeof stored.answer !== 'string'
  ) {
    return null
  }
  return storableAnswer(problem.problem_type, stored.answer)
}
