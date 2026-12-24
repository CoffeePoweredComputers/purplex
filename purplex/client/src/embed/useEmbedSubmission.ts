/**
 * Submit the visitor's answer and follow the task to its result.
 *
 * POST /api/submit/ (the token's problem only, no course or problem set:
 * the API records demo submissions under the embed's problem set), then the
 * task's SSE stream. The graded result becomes feedback props and a score
 * reported to the host page through the bridge, with the state a SPLICE host
 * keeps (embedState.ts). In a PrairieLearn embed (`scoreToken` given) the
 * score is reported once its signed score token has been fetched, with the
 * token; if that fails the score is reported without one (the host then
 * cannot give credit for it).
 */
import axios, { type AxiosInstance } from 'axios'
import { ref } from 'vue'
import type { ProbeReminderOutcome } from '@/components/activities/inputs/shared/useAskFirstReminder'
import type { ActivityProblem } from '@/components/activities/types'
import type { EmbedBridge } from '@/composables/useEmbedBridge'
import { type SSEErrorPayload, sseService } from '@/services/sseService'
import type { UnifiedSubmissionResult } from '@/types'
import { log } from '@/utils/logger'
import { embedProblemKind, type EmbedProblemKind } from './embedErrors'
import { type EmbedFeedback, feedbackFor, scoreOf } from './embedResults'
import { buildEmbedState } from './embedState'

export const SUBMIT_URL = '/api/submit/'

/** Why a submission produced no feedback. */
export type SubmissionProblem = EmbedProblemKind | 'failed' | 'timeout'

interface SubmitResponse {
  status: 'processing' | 'complete'
  task_id?: string
}

type StreamService = Pick<typeof sseService, 'connectToSubmission'>

export interface EmbedSubmissionOptions {
  bridge: Pick<EmbedBridge, 'reportScore' | 'sendEvent'>
  http?: AxiosInstance
  stream?: StreamService
  /** PrairieLearn embeds: the signed score token of a graded submission. */
  scoreToken?: (submissionId: string) => Promise<string | null>
  /** Feedback of an earlier submission, shown until the next one. */
  initialFeedback?: EmbedFeedback | null
}

export function useEmbedSubmission(options: EmbedSubmissionOptions) {
  const http = options.http ?? axios
  const stream = options.stream ?? sseService
  const { bridge } = options

  const submitting = ref(false)
  const feedback = ref<EmbedFeedback | null>(options.initialFeedback ?? null)
  const problem = ref<SubmissionProblem | null>(null)
  let disconnect: (() => void) | null = null

  function close(): void {
    disconnect?.()
    disconnect = null
  }

  function finish(outcome: SubmissionProblem | null): void {
    problem.value = outcome
    submitting.value = false
    close()
  }

  function graded(target: ActivityProblem, result: UnifiedSubmissionResult, rawInput: string): void {
    const mapped = feedbackFor(target, result, rawInput)
    if (!mapped) {
      finish('generic')
      return
    }
    feedback.value = mapped
    const score = scoreOf(result)
    const state = buildEmbedState(target, result, rawInput)
    const submissionId = result.submission_id
    if (!options.scoreToken || !submissionId) {
      bridge.reportScore(score, 100, { state })
      bridge.sendEvent('graded', { score })
      finish(null)
      return
    }
    bridge.sendEvent('graded', { score })
    finish(null)
    options
      .scoreToken(submissionId)
      .catch(error => {
        log.warn('Embed score token unavailable', error)
        return null
      })
      .then(scoreToken => {
        bridge.reportScore(score, 100, { state, scoreToken: scoreToken ?? undefined })
      })
  }

  /**
   * @param hintTypes Hints the visitor turned on for this attempt, sent as
   *   `activated_hints` the way ProblemSet.vue sends them (omitted when none).
   * @param probeReminder Probeable types: what happened with the ask-first reminder.
   */
  async function submit(
    target: ActivityProblem,
    rawInput: string,
    hintTypes: readonly string[] = [],
    probeReminder?: ProbeReminderOutcome
  ): Promise<void> {
    if (submitting.value) {
      return
    }
    submitting.value = true
    problem.value = null
    feedback.value = null
    close()
    bridge.sendEvent('submitted', { problem_type: target.problem_type })

    try {
      const body: Record<string, unknown> = { problem_slug: target.slug, raw_input: rawInput }
      if (hintTypes.length > 0) {
        body.activated_hints = hintTypes.map(hint_type => ({ hint_type, trigger_type: 'manual' }))
      }
      if (probeReminder) {
        body.probe_reminder = probeReminder
      }
      const { data } = await http.post<SubmitResponse>(SUBMIT_URL, body)
      if (data.status === 'complete') {
        graded(target, data as unknown as UnifiedSubmissionResult, rawInput)
        return
      }
      if (!data.task_id) {
        finish('generic')
        return
      }
      disconnect = await stream.connectToSubmission(
        data.task_id,
        (result: UnifiedSubmissionResult) => graded(target, result, rawInput),
        {
          onError: (error: SSEErrorPayload) => {
            log.warn('Embed submission failed', error)
            finish(error.timeout ? 'timeout' : 'failed')
          },
          onTimeout: () => finish('timeout'),
        }
      )
      // The stream may have finished before connectToSubmission returned.
      if (!submitting.value) {
        close()
      }
    } catch (error) {
      log.warn('Embed submission refused', error)
      finish(embedProblemKind(error))
    }
  }

  return { submitting, feedback, problem, submit, dispose: close }
}
