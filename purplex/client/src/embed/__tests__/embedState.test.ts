import { describe, expect, it } from 'vitest'
import { buildEmbedState, EMBED_STATE_VERSION, MAX_STATE_ANSWER_BYTES, restorableAnswer } from '../embedState'

const PROBLEM = { slug: 'sum-to-n', problem_type: 'debug_fix' }

describe('buildEmbedState', () => {
  it('is a flat, versioned state with the answer and the grade summary only', () => {
    const state = buildEmbedState(
      PROBLEM,
      { is_correct: true, completion_status: 'complete' },
      'def sum_to_n(n): ...'
    )
    expect(state).toEqual({
      v: EMBED_STATE_VERSION,
      problem: 'sum-to-n',
      problem_type: 'debug_fix',
      is_correct: true,
      completion_status: 'complete',
      answer: 'def sum_to_n(n): ...',
    })
    // Survives a host that stores it as JSON.
    expect(JSON.parse(JSON.stringify(state))).toEqual(state)
  })

  it('leaves the answer out for Refute and for an over-long answer', () => {
    expect(buildEmbedState({ slug: 'r', problem_type: 'refute' }, {}, '{"x": 1}').answer).toBeNull()
    const long = 'é'.repeat(MAX_STATE_ANSWER_BYTES / 2 + 1)
    expect(buildEmbedState(PROBLEM, {}, long).answer).toBeNull()
    expect(buildEmbedState(PROBLEM, {}, '').answer).toBeNull()
  })

  it('defaults a missing grade to not correct, no status', () => {
    const state = buildEmbedState(PROBLEM, {}, 'x')
    expect(state.is_correct).toBe(false)
    expect(state.completion_status).toBeNull()
  })
})

describe('restorableAnswer', () => {
  const stored = buildEmbedState(PROBLEM, { is_correct: false }, 'my code')

  it('returns the answer of a state for this problem, as an object or a JSON string', () => {
    expect(restorableAnswer(stored, PROBLEM)).toBe('my code')
    expect(restorableAnswer(JSON.stringify(stored), PROBLEM)).toBe('my code')
  })

  it.each([
    ['null', null],
    ['undefined', undefined],
    ['a number', 3],
    ['an array', [stored]],
    ['bad JSON', '{'],
    ['another problem', { ...stored, problem: 'other' }],
    ['another type', { ...stored, problem_type: 'eipl' }],
    ['another version', { ...stored, v: 2 }],
    ['no version', { ...stored, v: undefined }],
    ['a non-string answer', { ...stored, answer: 42 }],
    ['an over-long answer', { ...stored, answer: 'x'.repeat(MAX_STATE_ANSWER_BYTES + 1) }],
    ['a location-keyed state', { '': stored }],
  ])('ignores %s', (_label, state) => {
    expect(restorableAnswer(state, PROBLEM)).toBeNull()
  })

  it('never restores a Refute answer', () => {
    const refute = { slug: 'r', problem_type: 'refute' }
    expect(restorableAnswer({ ...stored, ...refute, answer: '{"x": 1}' }, refute)).toBeNull()
  })
})
