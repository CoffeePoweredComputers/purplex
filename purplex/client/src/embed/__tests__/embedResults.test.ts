import { describe, expect, it } from 'vitest'
import type { ActivityProblem } from '@/components/activities/types'
import type { UnifiedSubmissionResult } from '@/types'
import { EMBED_PROBLEM_TYPES, feedbackFor, isEmbeddableType, scoreOf } from '../embedResults'

function problem(problemType: string, showSegmentation = false): ActivityProblem {
  return {
    slug: 'p',
    problem_type: problemType,
    feedback_config: { show_segmentation: showSegmentation },
  } as unknown as ActivityProblem
}

function result(fields: Record<string, unknown>): UnifiedSubmissionResult {
  return {
    submission_id: 's1',
    score: 100,
    is_correct: true,
    completion_status: 'complete',
    user_input: 'answer',
    ...fields,
  } as unknown as UnifiedSubmissionResult
}

describe('embedResults', () => {
  it.each([
    [-5, 0],
    [150, 100],
    ['80', 80],
    [50.5, 50.5],
    [undefined, 0],
    ['full', 0],
    [Infinity, 0],
  ])('scoreOf clamps %s to %s', (score, expected) => {
    expect(scoreOf({ score })).toBe(expected)
  })

  it('shows every problem type', () => {
    for (const type of ['eipl', 'prompt', 'debug_fix', 'probeable_code', 'probeable_spec', 'mcq', 'refute']) {
      expect(isEmbeddableType(type)).toBe(true)
    }
    expect(EMBED_PROBLEM_TYPES).toHaveLength(7)
    expect(isEmbeddableType('unknown')).toBe(false)
    expect(isEmbeddableType(undefined)).toBe(false)
  })

  it.each(['prompt', 'debug_fix'])('maps %s like EiPL (versions and test rows)', (type) => {
    const testResults = [{ success: true, testsPassed: 1, totalTests: 1, test_results: [] }]
    const mapped = feedbackFor(
      problem(type),
      result({ result: { variations: [{ code: 'def f(): pass' }], test_results: testResults } }),
      'x'
    )
    expect(mapped).toEqual({
      progress: 1,
      codeResults: ['def f(): pass'],
      testResults,
      userPrompt: 'answer',
      segmentation: null,
    })
  })

  it.each([
    ['probeable_code', false],
    ['probeable_spec', true],
  ])('maps %s to its one graded version', (type, segmentationOn) => {
    const ladder = [{ success: false, testsPassed: 1, totalTests: 3, lockedCount: 1, test_results: [] }]
    const segmentation = { segment_count: 1, passed: true }
    const mapped = feedbackFor(
      problem(type, segmentationOn),
      result({
        score: 33,
        result: { student_code: 'def g(x): return x', test_results: ladder, segmentation },
      }),
      'x'
    )
    expect(mapped).toEqual({
      progress: 33,
      codeResults: ['def g(x): return x'],
      testResults: ladder,
      userPrompt: 'answer',
      segmentation: segmentationOn ? segmentation : null,
    })
  })

  it('maps an MCQ submit response to mcqResult', () => {
    const mapped = feedbackFor(
      problem('mcq'),
      result({
        status: 'complete',
        score: 0,
        is_correct: false,
        completion_status: 'incomplete',
        selected_option: { id: 'a', text: 'A' },
        correct_option: { id: 'b', text: 'B', explanation: 'because' },
      }),
      'a'
    )
    expect(mapped?.mcqResult).toEqual({
      is_correct: false,
      score: 0,
      submission_id: 's1',
      selected_option: { id: 'a', text: 'A' },
      correct_option: { id: 'b', text: 'B', explanation: 'because' },
      selected_options: undefined,
      correct_options: undefined,
      completion_status: 'incomplete',
    })
    expect(mapped?.codeResults).toEqual([])
  })

  it('invents no correct answer when the MCQ response has none', () => {
    const verdict = {
      selected_option: { id: 'a', text: 'A' },
      selected_options: [{ id: 'a', text: 'A' }],
      is_correct: false,
    }
    const mapped = feedbackFor(
      problem('mcq'),
      result({ status: 'complete', score: 0, ...verdict, result: verdict }),
      'a'
    )
    expect(mapped?.mcqResult?.is_correct).toBe(false)
    expect(mapped?.mcqResult?.correct_option).toBeUndefined()
    expect(mapped?.mcqResult?.correct_options).toBeUndefined()
  })

  it('maps a Refute submit response to refuteResult', () => {
    const mapped = feedbackFor(
      problem('refute'),
      result({
        status: 'complete',
        input_args: { x: -5 },
        result_value: -10,
        claim_disproven: true,
        execution_success: true,
        execution_error: null,
        claim_text: 'Always positive',
        function_signature: 'def f(x: int) -> int',
      }),
      '{"x": -5}'
    )
    expect(mapped?.refuteResult).toEqual({
      claim_disproven: true,
      input_args: { x: -5 },
      result_value: -10,
      execution_success: true,
      execution_error: undefined,
      claim_text: 'Always positive',
      function_signature: 'def f(x: int) -> int',
      score: 100,
    })
  })

  it('gives no feedback for a Refute attempt the checker could not run', () => {
    // The API answers {status: "complete"} without the attempt's outcome.
    expect(feedbackFor(problem('refute'), result({ status: 'complete' }), 'x')).toBeNull()
  })
})
