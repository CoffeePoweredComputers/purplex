import type { AxiosInstance } from 'axios'
import { describe, expect, it, vi } from 'vitest'
import type { ActivityProblem } from '@/components/activities/types'
import type { SSEOptions } from '@/services/sseService'
import type { UnifiedSubmissionResult } from '@/types'
import { SUBMIT_URL, useEmbedSubmission } from '../useEmbedSubmission'

const PROBLEM = {
  slug: 'explain-me',
  problem_type: 'eipl',
  feedback_config: { show_segmentation: true },
} as unknown as ActivityProblem

const RESULT = {
  submission_id: 's1',
  problem_type: 'eipl',
  score: 67,
  is_correct: false,
  completion_status: 'partial',
  problem_slug: 'explain-me',
  user_input: 'adds two numbers',
  result: {
    variations: [{ code: 'def f(): pass' }, { code: 'def g(): pass' }, { code: 'def h(): pass' }],
    test_results: [{ success: true }, { success: true }, { success: false }],
    segmentation: { segment_count: 1, passed: true },
  },
} as unknown as UnifiedSubmissionResult

type Connect = (
  taskId: string,
  onSuccess: (result: UnifiedSubmissionResult) => void,
  options: SSEOptions
) => Promise<() => void>

function setup(post: () => Promise<unknown>, connect?: Connect) {
  const bridge = { reportScore: vi.fn(), sendEvent: vi.fn() }
  const http = { post: vi.fn(post) } as unknown as AxiosInstance
  const disconnect = vi.fn()
  const connectToSubmission = vi.fn(connect ?? (() => Promise.resolve(disconnect)))
  const submission = useEmbedSubmission({ bridge, http, stream: { connectToSubmission } })
  return { submission, bridge, http, connectToSubmission, disconnect }
}

const accepted = () => Promise.resolve({ data: { status: 'processing', task_id: 'task-1' } })

function refusal(status: number, code?: string) {
  return Object.assign(new Error('refused'), { response: { status, data: { code } } })
}

describe('useEmbedSubmission', () => {
  it('submits the answer for the embed problem only, then follows the task', async () => {
    const { submission, http, connectToSubmission, bridge } = setup(accepted)
    await submission.submit(PROBLEM, 'adds two numbers')

    expect(http.post).toHaveBeenCalledWith(SUBMIT_URL, {
      problem_slug: 'explain-me',
      raw_input: 'adds two numbers',
    })
    expect(connectToSubmission).toHaveBeenCalledWith('task-1', expect.any(Function), expect.any(Object))
    expect(submission.submitting.value).toBe(true)
    expect(bridge.sendEvent).toHaveBeenCalledWith('submitted', { problem_type: 'eipl' })
  })

  it('sends what happened with the ask-first reminder', async () => {
    const { submission, http } = setup(accepted)
    await submission.submit(PROBLEM, 'adds two numbers', [], 'accepted')
    expect(http.post).toHaveBeenCalledWith(SUBMIT_URL, {
      problem_slug: 'explain-me',
      raw_input: 'adds two numbers',
      probe_reminder: 'accepted',
    })
  })

  it('shows the graded result and reports the score to the host', async () => {
    const disconnect = vi.fn()
    const { submission, bridge } = setup(accepted, (_id, onSuccess) => {
      setTimeout(() => onSuccess(RESULT))
      return Promise.resolve(disconnect)
    })
    await submission.submit(PROBLEM, 'adds two numbers')
    await new Promise(resolve => setTimeout(resolve))

    expect(submission.submitting.value).toBe(false)
    expect(submission.feedback.value).toEqual({
      progress: 2,
      codeResults: ['def f(): pass', 'def g(): pass', 'def h(): pass'],
      testResults: RESULT.result.test_results,
      userPrompt: 'adds two numbers',
      segmentation: { segment_count: 1, passed: true },
    })
    expect(bridge.reportScore).toHaveBeenCalledWith(67, 100, {
      state: {
        v: 1,
        problem: 'explain-me',
        problem_type: 'eipl',
        is_correct: false,
        completion_status: 'partial',
        answer: 'adds two numbers',
      },
    })
    expect(bridge.sendEvent).toHaveBeenCalledWith('graded', { score: 67 })
    expect(disconnect).toHaveBeenCalled()
  })

  it.each([
    [refusal(429, 'demo_limit_reached'), 'limit'],
    [refusal(503, 'demo_unavailable'), 'unavailable'],
    [refusal(429, 'rate_limited'), 'unavailable'],
    [refusal(400, 'embed_scope'), 'generic'],
  ])('a refused submission ends with a message (%#)', async (error, kind) => {
    const { submission, connectToSubmission, bridge } = setup(() => Promise.reject(error))
    await submission.submit(PROBLEM, 'x')
    expect(submission.problem.value).toBe(kind)
    expect(submission.submitting.value).toBe(false)
    expect(connectToSubmission).not.toHaveBeenCalled()
    expect(bridge.reportScore).not.toHaveBeenCalled()
  })

  it('handles the stream timing out', async () => {
    const { submission } = setup(accepted, (_id, _ok, options) => {
      options.onTimeout?.()
      return Promise.resolve(vi.fn())
    })
    await submission.submit(PROBLEM, 'x')
    expect(submission.problem.value).toBe('timeout')
    expect(submission.submitting.value).toBe(false)
  })

  it('handles a failed task', async () => {
    const { submission, bridge } = setup(accepted, (_id, _ok, options) => {
      options.onError?.({ error: 'boom', status: 'failed' })
      return Promise.resolve(vi.fn())
    })
    await submission.submit(PROBLEM, 'x')
    expect(submission.problem.value).toBe('failed')
    expect(bridge.reportScore).not.toHaveBeenCalled()
  })

  it('ignores a second submit while one is running', async () => {
    const { submission, http } = setup(accepted)
    await submission.submit(PROBLEM, 'x')
    await submission.submit(PROBLEM, 'y')
    expect(http.post).toHaveBeenCalledTimes(1)
  })
})

describe('useEmbedSubmission in a PrairieLearn embed', () => {
  function setupPl(scoreToken: (id: string) => Promise<string | null>) {
    const bridge = { reportScore: vi.fn(), sendEvent: vi.fn() }
    const http = { post: vi.fn(accepted) } as unknown as AxiosInstance
    const connectToSubmission = vi.fn((_id: string, onSuccess: (r: UnifiedSubmissionResult) => void) => {
      setTimeout(() => onSuccess(RESULT))
      return Promise.resolve(vi.fn())
    })
    const tokens = vi.fn(scoreToken)
    const submission = useEmbedSubmission({
      bridge,
      http,
      stream: { connectToSubmission },
      scoreToken: tokens,
    })
    return { submission, bridge, tokens }
  }

  it('reports the score with its signed token for that submission', async () => {
    const { submission, bridge, tokens } = setupPl(() => Promise.resolve('pxs1.t.m'))
    await submission.submit(PROBLEM, 'adds two numbers')
    await vi.waitFor(() => expect(bridge.reportScore).toHaveBeenCalled())

    expect(tokens).toHaveBeenCalledWith('s1')
    expect(bridge.reportScore).toHaveBeenCalledTimes(1)
    expect(bridge.reportScore).toHaveBeenCalledWith(
      67,
      100,
      expect.objectContaining({ scoreToken: 'pxs1.t.m' })
    )
  })

  it('still reports the score, without a token, when none can be had', async () => {
    const { submission, bridge } = setupPl(() => Promise.reject(new Error('403')))
    await submission.submit(PROBLEM, 'adds two numbers')
    await vi.waitFor(() => expect(bridge.reportScore).toHaveBeenCalled())

    expect(bridge.reportScore).toHaveBeenCalledWith(
      67,
      100,
      expect.objectContaining({ scoreToken: undefined })
    )
    expect(submission.feedback.value).not.toBeNull()
  })
})
