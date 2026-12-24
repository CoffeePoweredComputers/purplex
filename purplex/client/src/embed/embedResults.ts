/**
 * Turn a graded submission into the props of the existing feedback
 * component, per problem type, and the score reported to the host.
 *
 * Each adapter mirrors how ProblemSet.vue maps that type's result: the SSE
 * completion event for the async types, the submit response itself for the
 * synchronous ones (MCQ, Refute).
 */
import type { ActivityProblem, McqResult, SegmentationData } from '@/components/activities/types'
import type { UnifiedSubmissionResult } from '@/types'

/** Problem types the embed page can show. */
export const EMBED_PROBLEM_TYPES: readonly string[] = [
  'eipl',
  'prompt',
  'debug_fix',
  'probeable_code',
  'probeable_spec',
  'mcq',
  'refute',
]

export function isEmbeddableType(problemType: string | undefined): boolean {
  return problemType !== undefined && EMBED_PROBLEM_TYPES.includes(problemType)
}

/** What RefuteFeedback shows (its `refuteResult` prop). */
export interface RefuteResult {
  claim_disproven: boolean
  input_args: Record<string, unknown>
  result_value: unknown
  execution_success: boolean
  execution_error?: string
  execution_error_code?: string
  execution_error_params?: Record<string, unknown>
  claim_text?: string
  function_signature?: string
  score?: number
}

/** Props for FeedbackSelector that depend on the result. */
export interface EmbedFeedback {
  progress: number
  codeResults: string[]
  testResults: unknown[]
  userPrompt: string
  segmentation: SegmentationData | null
  mcqResult?: McqResult
  refuteResult?: RefuteResult
}

type FeedbackAdapter = (
  problem: ActivityProblem,
  result: UnifiedSubmissionResult,
  rawInput: string
) => EmbedFeedback | null

interface TestResultEntry {
  success?: boolean
}

interface EiplPayload {
  variations?: Array<{ code: string }>
  test_results?: TestResultEntry[]
  segmentation?: SegmentationData | null
}

interface ProbeablePayload {
  student_code?: string
  test_results?: unknown[]
  segmentation?: SegmentationData | null
}

/** The result's own fields (sync responses carry them at the top level). */
type Fields = Record<string, unknown>

/**
 * Same mapping as ProblemSet.vue's EiPL branch, which also serves Prompt and
 * Debug-fix (Debug-fix sends the visitor's code as the single variation).
 */
const eiplFeedback: FeedbackAdapter = (problem, result, rawInput) => {
  const payload = (result.result ?? {}) as EiplPayload
  const codeResults = payload.variations?.map(v => v.code) ?? result.variations ?? []
  const testResults = (payload.test_results ?? result.test_results ?? []) as TestResultEntry[]
  const segmentation = payload.segmentation ?? (result.segmentation as SegmentationData | undefined) ?? null
  return {
    progress: testResults.filter(r => r.success).length,
    codeResults,
    testResults,
    userPrompt: result.user_input ?? rawInput,
    segmentation: problem.feedback_config?.show_segmentation ? segmentation : null,
  }
}

/** Same mapping as ProblemSet.vue's probeable branch: one graded version. */
const probeableFeedback: FeedbackAdapter = (problem, result, rawInput) => {
  const payload = (result.result ?? {}) as ProbeablePayload
  return {
    progress: result.score ?? 0,
    codeResults: [payload.student_code ?? ''],
    testResults: payload.test_results ?? [],
    userPrompt: result.user_input ?? rawInput,
    segmentation: problem.feedback_config?.show_segmentation
      ? (payload.segmentation ?? null)
      : null,
  }
}

const noCodeFeedback = (result: UnifiedSubmissionResult, rawInput: string): EmbedFeedback => ({
  progress: result.score ?? 0,
  codeResults: [],
  testResults: [],
  userPrompt: result.user_input ?? rawInput,
  segmentation: null,
})

/** Same mapping as ProblemSet.vue's MCQ handling (sync response). */
const mcqFeedback: FeedbackAdapter = (_problem, result, rawInput) => {
  const fields = { ...(result as unknown as Fields), ...((result.result ?? {}) as Fields) }
  return {
    ...noCodeFeedback(result, rawInput),
    mcqResult: {
      is_correct: Boolean(fields.is_correct ?? result.is_correct),
      score: result.score ?? 0,
      submission_id: result.submission_id,
      selected_option: (fields.selected_option as McqResult['selected_option']) ?? { id: '', text: '' },
      correct_option: fields.correct_option as McqResult['correct_option'],
      selected_options: fields.selected_options as McqResult['selected_options'],
      correct_options: fields.correct_options as McqResult['correct_options'],
      completion_status: result.completion_status,
    },
  }
}

/**
 * What RefuteFeedback shows of a submit response, which carries the attempt's
 * outcome at the top level, or of last-submission's `refute_result`. Null
 * without `claim_disproven`: the checker itself failed (nothing was graded).
 */
export function refuteResultOf(response: object | null | undefined): RefuteResult | null {
  const fields = (response ?? {}) as Fields
  if (typeof fields.claim_disproven !== 'boolean') {
    return null
  }
  return {
    claim_disproven: fields.claim_disproven,
    input_args: (fields.input_args as Record<string, unknown>) ?? {},
    result_value: fields.result_value,
    execution_success: Boolean(fields.execution_success),
    execution_error: (fields.execution_error as string | null) ?? undefined,
    execution_error_code: fields.execution_error_code as string | undefined,
    execution_error_params: fields.execution_error_params as Record<string, unknown> | undefined,
    claim_text: fields.claim_text as string | undefined,
    function_signature: fields.function_signature as string | undefined,
    score: fields.score as number | undefined,
  }
}

const refuteFeedback: FeedbackAdapter = (_problem, result, rawInput) => {
  const refuteResult = refuteResultOf(result)
  return refuteResult && { ...noCodeFeedback(result, rawInput), refuteResult }
}

const FEEDBACK_ADAPTERS: Record<string, FeedbackAdapter> = {
  eipl: eiplFeedback,
  prompt: eiplFeedback,
  debug_fix: eiplFeedback,
  probeable_code: probeableFeedback,
  probeable_spec: probeableFeedback,
  mcq: mcqFeedback,
  refute: refuteFeedback,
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
