import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import axios from 'axios'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../../../composables/useProgrammingLanguages'
import { openPanel, respond, stored } from './panel'

vi.mock('axios', () => ({ default: { get: vi.fn(), put: vi.fn() } }))

beforeEach(async () => {
  resetProgrammingLanguagesCache()
  vi.mocked(axios.get).mockImplementation(respond)
  await loadProgrammingLanguages()
})

afterEach(() => {
  resetProgrammingLanguagesCache()
  document.body.innerHTML = ''
})

type Panel = Awaited<ReturnType<typeof openPanel>>

const isBlocked = ({ at }: Panel) => at('authoring-save').attributes('aria-disabled') === 'true'
const typeOf = ({ at }: Panel, id: string) => at(id).attributes('type')

describe('a multiple choice question', () => {
  it('has no function, no language and no code font buttons', async () => {
    const { at } = await openPanel('mcq')
    expect(at('authoring-field-programming_language').exists()).toBe(false)
    expect(at('signature-edit').exists()).toBe(false)
    expect(at('authoring-font-larger').exists()).toBe(false)
    expect(at('authoring-pane').isVisible()).toBe(true)
  })

  it('goes back to Python when a Java problem becomes one', async () => {
    const { editor } = await openPanel('debug_fix')
    editor.setProgrammingLanguage('java')
    editor.changeProblemType('mcq')
    expect(editor.programmingLanguage.value).toBeNull()
  })

  it('is written from nothing to a payload', async () => {
    const panel = await openPanel('mcq')
    const { at, editor, open, stateOf, type } = panel
    await type('authoring-field-title', 'Evens')
    await open('question')
    expect(stateOf('question')).toBe('empty')
    await type('authoring-field-question_text', 'Which is even?')
    await type('option-0-text', '3')
    await type('option-1-text', '4')
    await type('option-1-explanation', 'Four is two twos.')
    expect(at('options-message').text()).toBe('Mark the correct answer.')
    expect(isBlocked(panel)).toBe(true)
    await at('option-1-correct').setValue(true)
    expect(stateOf('question')).toBe('ok')
    expect(isBlocked(panel)).toBe(false)
    const payload = editor.buildPayload()
    expect(payload).toMatchObject({
      question_text: 'Which is even?',
      options: [
        { text: '3', is_correct: false },
        { text: '4', is_correct: true, explanation: 'Four is two twos.' },
      ],
      allow_multiple: false,
      shuffle_options: false,
    })
    expect(payload).not.toHaveProperty('test_cases')
  })

  it('says which explanations students get', async () => {
    const { at, open } = await openPanel('mcq', stored('mcq'))
    await open('question')
    const placeholder = (i: number) => at(`option-${i}-explanation`).attributes('placeholder')
    expect(placeholder(0)).toBe('Why this is right')
    expect(placeholder(1)).toBe('Not shown: this option is not marked correct')
    await at('option-1-correct').setValue(true)
    expect(placeholder(1)).toBe('Why this is right')
  })

  it('counts several problems with the options in one entry', async () => {
    const { at, open, type } = await openPanel('mcq', stored('mcq'))
    await open('question')
    await type('option-0-text', '')
    expect(at('authoring-missing-options').text()).toBe('Option A')
    await type('option-1-text', '')
    expect(at('authoring-missing-options').text()).toBe('Options (2)')
    expect(at('authoring-tab-question').text()).toContain('2 things missing')
  })

  it('blocks on an empty option and goes to it', async () => {
    const panel = await openPanel('mcq', stored('mcq'))
    await panel.open('question')
    await panel.at('option-add').trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('option_3_text')
    expect(isBlocked(panel)).toBe(true)
    await panel.open('basics')
    await panel.at('authoring-missing-options').trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('option_3_text')
    await panel.at('option-3-remove').trigger('click')
    expect(isBlocked(panel)).toBe(false)
  })

  it('asks which of several correct options stays', async () => {
    const panel = await openPanel('mcq', stored('mcq'))
    await panel.open('question')
    expect(typeOf(panel, 'option-0-correct')).toBe('checkbox')
    await panel.at('authoring-field-allow_multiple').setValue(false)
    expect(panel.at('options-message').text()).toContain('Several options are marked')
    expect(isBlocked(panel)).toBe(true)
    await panel.at('option-2-correct').setValue(false)
    expect(isBlocked(panel)).toBe(false)
    expect(typeOf(panel, 'option-0-correct')).toBe('radio')
  })
})

describe('what students see', () => {
  it('follows what the author writes', async () => {
    const { at, open, type } = await openPanel('mcq', stored('mcq'))
    const preview = () => at('student-preview').text()
    expect(preview()).toContain('Which are even?')
    await open('question')
    await type('option-1-text', 'three')
    expect(preview()).toContain('three')
    expect(at('student-preview').findAll('input[type="checkbox"]')).toHaveLength(3)
    expect(at('preview-note').text()).toContain('different order')
    await at('authoring-field-shuffle_options').setValue(false)
    expect(at('preview-note').text()).toContain('Everyone sees this order')
  })

  it('can be answered, and shows the result of that answer', async () => {
    const { at, dirty } = await openPanel('mcq', stored('mcq'))
    await at('preview-result').trigger('click')
    expect(at('student-preview').text()).toContain('Correct!')
    expect(at('student-preview').text()).toContain('Two is even.')
    await at('preview-answering').trigger('click')
    await at('student-preview').findAll('.mcq-option')[0].trigger('click')
    await at('student-preview').find('#submitButton').trigger('click')
    // One of the two right ones
    expect(at('student-preview').text()).toContain('Partially Correct')
    expect(at('student-preview').text()).toContain('50%')
    expect(dirty.isDirty.value).toBe(false)
  })

  it('starts again when the way to answer changes', async () => {
    const { at, open } = await openPanel('mcq', stored('mcq'))
    await at('student-preview').findAll('.mcq-option')[0].trigger('click')
    await open('question')
    await at('authoring-field-allow_multiple').setValue(false)
    expect(at('student-preview').findAll('.mcq-option--selected')).toHaveLength(0)
    await at('student-preview').findAll('.mcq-option')[1].trigger('click')
    await at('preview-result').trigger('click')
    expect(at('student-preview').text()).toContain('Incorrect')
  })

  it('has no result before an option is correct', async () => {
    const { at } = await openPanel('mcq')
    await at('preview-result').trigger('click')
    expect(at('student-preview').text()).toContain('once an option is marked correct')
  })
})

it('saving sends the options once, and not again when nothing changed', async () => {
  const problem = stored('mcq')
  const { api, editor, open, type } = await openPanel('mcq', problem)
  await editor.saveProblem()
  expect(api.updateProblem.mock.calls[0][1]).not.toHaveProperty('options')
  await open('question')
  await type('option-0-text', 'two')
  await editor.saveProblem()
  expect(api.updateProblem.mock.calls[1][1]).toMatchObject({
    options: [{ id: 'a', text: 'two', explanation: 'Two is even.' }, { id: 'b' }, { id: 'c' }],
    allow_multiple: true,
  })
  await editor.saveProblem()
  expect(api.updateProblem.mock.calls[2][1]).not.toHaveProperty('options')
})
