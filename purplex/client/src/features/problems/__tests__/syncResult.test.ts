import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import RefuteFeedback from '@/components/activities/feedback/RefuteFeedback.vue'
import { useFeedbackState } from '@/composables/useFeedbackState'
import ProblemSet from '../ProblemSet.vue'

/** The parts of the page that handleSyncSubmissionResult works on. */
function page(currentSlug = 'p') {
  const { feedback, set } = useFeedbackState()
  return {
    feedback,
    setFeedback: set,
    problems: [{ slug: 'p' }, { slug: 'other' }],
    problemStatuses: {} as Record<string, { status: string }>,
    submissionHistoryMap: {},
    currentAttemptHints: new Set(),
    loading: true,
    getCurrentProblem: () => ({ slug: currentSlug }),
    $t: (key: string) => key,
    $route: { params: { slug: 'set' } },
    courseId: null,
    notify: { error: vi.fn(), success: vi.fn(), warning: vi.fn() },
    logger: { info: vi.fn(), error: vi.fn(), debug: vi.fn(), warn: vi.fn() },
    clearOptimistic: vi.fn(),
    updateProgress: vi.fn(),
    loadSubmissionHistory: vi.fn().mockResolvedValue(undefined),
    submissionCache: { buildKey: () => 'key', set: vi.fn(), get: vi.fn(), invalidate: vi.fn() },
    submissionTracking: { removeSubmission: vi.fn(), isSubmitting: () => false },
  }
}

const { handleSyncSubmissionResult } = (ProblemSet as unknown as {
  methods: { handleSyncSubmissionResult: (...args: unknown[]) => void }
}).methods

const submit = (context: ReturnType<typeof page>, response: object, raw = '{"n": 0}') =>
  handleSyncSubmissionResult.call(context, response, 'p', raw)

const refuted = {
  problem_type: 'refute',
  submission_id: 's1',
  is_correct: true,
  score: 100,
  claim_disproven: true,
  input_args: { n: 0 },
  result_value: 0,
  execution_success: true,
  claim_text: 'halve always returns a smaller number',
  function_signature: 'def halve(n: int) -> int',
}

describe('the result shown after an immediate submission', () => {
  it.each([
    ['python', '"n": 0'],
    ['java', 'halve(0)'],
    ['c', 'halve(0)'],
  ])('shows a Refute attempt in %s', (programmingLanguage, call) => {
    const context = page()
    submit(context, refuted)
    expect(context.feedback.mcqResult).toBeNull()

    const panel = mount(RefuteFeedback, {
      props: { programmingLanguage, refuteResult: context.feedback.refuteResult as never },
    })
    expect(panel.find('.no-result').exists()).toBe(false)
    expect(panel.find('.input-display').text()).toContain(call)
    expect(panel.find('.output-display code').text()).toBe('0')
    // Coming back to the problem shows it again
    expect(context.submissionCache.set).toHaveBeenCalledWith(
      'key', expect.objectContaining({ refute_result: context.feedback.refuteResult }),
    )
  })

  it('shows an MCQ answer', () => {
    const context = page()
    submit(context, {
      problem_type: 'mcq', submission_id: 's2', is_correct: false, score: 0,
      selected_option: { id: 'a', text: 'A' },
    }, 'a')
    expect(context.feedback.refuteResult).toBeNull()
    expect(context.feedback.mcqResult).toMatchObject({
      is_correct: false, selected_option: { id: 'a', text: 'A' },
    })
    expect(context.problemStatuses.p.status).toBe('in_progress')
  })

  it('leaves the panel of another problem alone', () => {
    const context = page('other')
    submit(context, refuted)
    expect(context.feedback.refuteResult).toBeNull()
    expect(context.submissionCache.set).toHaveBeenCalled()
  })

  it('does not call an attempt that was not graded incorrect', () => {
    const context = page()
    submit(context, { problem_type: 'refute', submission_id: 's3', is_correct: false, score: 0 })
    expect(context.notify.error).toHaveBeenCalledWith('problems.problemSet.notify.failedToGetResults')
    expect(context.notify.warning).not.toHaveBeenCalled()
    expect(context.problemStatuses).toEqual({})
    expect(context.submissionCache.set).not.toHaveBeenCalled()
    expect(context.loading).toBe(false)
  })
})

describe('a Refute function that stopped with an error', () => {
  it('is named when its exception has no text', () => {
    const panel = mount(RefuteFeedback, {
      props: {
        refuteResult: {
          claim_disproven: false, input_args: { n: 0 }, result_value: null,
          execution_success: false, execution_error: '',
          execution_error_code: 'function_error',
          execution_error_params: { detail: 'AssertionError' },
        },
      },
    })
    expect(panel.find('.error-display').text()).toContain('AssertionError')
  })

  it('is explained by its code', () => {
    const panel = mount(RefuteFeedback, {
      props: {
        refuteResult: {
          claim_disproven: false, input_args: { n: 0 }, result_value: null,
          execution_success: false, execution_error: 'Server text',
          execution_error_code: 'function_timeout', execution_error_params: {},
        },
      },
    })
    expect(panel.text()).not.toContain('Server text')
  })
})
