/**
 * Turn a graded submission into the props of the existing feedback
 * component, per problem type, and the score reported to the host.
 *
 * Only EiPL is wired up so far. Another type is added by giving it an entry
 * in FEEDBACK_ADAPTERS (mirroring how ProblemSet.vue maps that type's result)
 * and listing it in EMBED_PROBLEM_TYPES.
 */
import type { ActivityProblem } from '@/components/activities/types'
import type { UnifiedSubmissionResult } from '@/types'

/** Problem types the embed page can show. */
export const EMBED_PROBLEM_TYPES: readonly string[] = ['eipl']

export function isEmbeddableType(problemType: string | undefined): boolean {
  return problemType !== undefined && EMBED_PROBLEM_TYPES.includes(problemType)
}

/** Props for FeedbackSelector that depend on the result. */
export interface EmbedFeedback {
  progress: number
  codeResults: string[]
  testResults: unknown[]
  userPrompt: string
  segmentation: unknown
}

type FeedbackAdapter = (
  problem: ActivityProblem,
  result: UnifiedSubmissionResult,
  rawInput: string
) => EmbedFeedback

interface TestResultEntry {
  success?: boolean
}

interface EiplPayload {
  variations?: Array<{ code: string }>
  test_results?: TestResultEntry[]
  segmentation?: unknown
}

/** Same mapping as ProblemSet.vue's EiPL branch. */
const eiplFeedback: FeedbackAdapter = (problem, result, rawInput) => {
  const payload = (result.result ?? {}) as EiplPayload
  const codeResults = payload.variations?.map(v => v.code) ?? result.variations ?? []
  const testResults = (payload.test_results ?? result.test_results ?? []) as TestResultEntry[]
  const segmentation = payload.segmentation ?? result.segmentation ?? null
  return {
    progress: testResults.filter(r => r.success).length,
    codeResults,
    testResults,
    userPrompt: result.user_input ?? rawInput,
    segmentation: problem.feedback_config?.show_segmentation ? segmentation : null,
  }
}

const FEEDBACK_ADAPTERS: Record<string, FeedbackAdapter> = {
  eipl: eiplFeedback,
}

export function feedbackFor(
  problem: ActivityProblem,
  result: UnifiedSubmissionResult,
  rawInput: string
): EmbedFeedback | null {
  const adapter = FEEDBACK_ADAPTERS[problem.problem_type]
  return adapter ? adapter(problem, result, rawInput) : null
}

/** The submission's score (0..100), clamped; 0 when missing. */
export function scoreOf(result: { score?: unknown }): number {
  const score = Number(result.score)
  return Number.isFinite(score) ? Math.min(100, Math.max(0, score)) : 0
}
