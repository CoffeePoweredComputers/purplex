import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MAX_OPTIONS, type McqQuestion, useMcqOptions } from '../useMcqOptions'

const STORED: McqQuestion = {
  question_text: 'What is 2 + 2?',
  options: [
    { id: 'a', text: '4', is_correct: true, explanation: 'Count' },
    { id: 'b', text: '3' },
    { id: 'c', text: 'four', is_correct: true },
  ],
  allow_multiple: true,
  shuffle_options: true,
}

describe('useMcqOptions', () => {
  let mcq: ReturnType<typeof useMcqOptions>

  beforeEach(() => {
    mcq = useMcqOptions()
  })

  it('starts with the two options a question needs', () => {
    expect(mcq.options.value.map(({ text }) => text)).toEqual(['', ''])
    expect(mcq.canRemove.value).toBe(false)
    expect(mcq.getFieldsForApi()).toMatchObject({
      question_text: '', allow_multiple: false, shuffle_options: false,
    })
    expect(mcq.getFieldsForApi().options).toHaveLength(2)
  })

  it('an unchanged question does not send its options again', () => {
    mcq.load(STORED)
    expect(mcq.getFieldsForApi()).toEqual({ question_text: 'What is 2 + 2?', shuffle_options: true })
    expect(mcq.allowMultiple.value).toBe(true)
  })

  it('an edit sends every option with its id, also an empty one', () => {
    mcq.load(STORED)
    mcq.options.value[1].text = ''
    expect(mcq.getFieldsForApi()).toMatchObject({
      options: [STORED.options[0], { id: 'b', text: '' }, STORED.options[2]], allow_multiple: true,
    })
    expect(STORED.options[1].text).toBe('3')
    mcq.markSaved()
    expect(mcq.areOptionsEdited.value).toBe(false)
  })

  it('marks one option, or several where that is allowed', () => {
    mcq.markCorrect(0)
    mcq.markCorrect(1)
    expect(mcq.options.value.map(option => option.is_correct)).toEqual([false, true])
    mcq.allowMultiple.value = true
    mcq.markCorrect(0)
    expect(mcq.correctOptions.value).toHaveLength(2)
  })

  it('leaves the marks when several are no longer allowed: the author chooses', () => {
    mcq.load(STORED)
    mcq.allowMultiple.value = false
    expect(mcq.correctOptions.value).toHaveLength(2)
    expect(mcq.marksSeveral.value).toBe(true)
    mcq.markCorrect(0)
    expect(mcq.correctOptions.value.map(({ id }) => id)).toEqual(['c'])
    expect(mcq.marksSeveral.value).toBe(false)
  })

  it('has between two and six options, each with its own id', () => {
    vi.spyOn(Date, 'now').mockReturnValue(5)
    for (let i = 0; i < MAX_OPTIONS; i++) {
      mcq.addOption()
    }
    expect(mcq.options.value).toHaveLength(MAX_OPTIONS)
    expect(mcq.canAddMore.value).toBe(false)
    expect(new Set(mcq.options.value.map(({ id }) => id)).size).toBe(MAX_OPTIONS)
    for (let i = 0; i < MAX_OPTIONS; i++) {
      mcq.removeOption(0)
    }
    expect(mcq.options.value).toHaveLength(2)
    vi.restoreAllMocks()
  })

  it('forgets everything for the next problem', () => {
    mcq.load(STORED)
    mcq.reset()
    expect(mcq.questionText.value).toBe('')
    expect(mcq.shuffleOptions.value).toBe(false)
    expect(mcq.getFieldsForApi()).toHaveProperty('options')
  })
})
