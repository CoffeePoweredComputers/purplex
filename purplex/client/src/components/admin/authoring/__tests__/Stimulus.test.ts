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

async function openStimulus(problem = stored('prompt')) {
  const panel = await openPanel('prompt', problem)
  await panel.open('stimulus')
  const valueOf = (id: string) => (panel.at(id).element as HTMLInputElement).value
  const isBlocked = () => panel.at('authoring-save').attributes('aria-disabled') === 'true'
  return { ...panel, valueOf, isBlocked, preview: () => panel.at('stimulus-preview').text() }
}

describe('the pane of a Prompt problem', () => {
  it('starts hidden and opens', async () => {
    const { at, wrapper } = await openPanel('prompt', stored('prompt'))
    expect(at('authoring-pane').attributes('style')).toContain('display: none')
    await at('authoring-pane-show').trigger('click')
    await flushPromises()
    expect(at('authoring-pane').attributes('style')).not.toContain('display: none')
    expect(wrapper.find('#reference_solution').exists()).toBe(true)
  })

  it('opens when the author goes to the missing signature', async () => {
    const { at } = await openPanel('prompt')
    await at('authoring-missing-function_signature').trigger('click')
    await flushPromises()
    expect(at('authoring-pane').attributes('style')).not.toContain('display: none')
    expect(document.activeElement?.id).toBe('signature_name')
  })
})

describe('calls', () => {
  it('are edited by parameter and shown as students see them', async () => {
    const { editor, preview, type, valueOf } = await openStimulus()
    expect(valueOf('call-0-input-0')).toBe('[1,2]')
    expect(preview()).toContain('evens(nums=[1, 2], k=3)')
    await type('call-0-input-0', '[5]')
    await type('call-0-return', '8')
    expect(preview()).toContain('evens(nums=[5], k=3)')
    expect(editor.buildPayload()).toMatchObject({
      display_mode: 'function_table',
      display_data: { schema_version: 1, calls: [
        { args: [[5], 3], return_value: 8 }, { args: [[], 1], return_value: 1 },
      ] },
    })
  })

  it.each([
    ['java', 'evens({1, 2}, 3)'],
    ['c', 'evens({1, 2}, 3)'],
  ])('take and show the literals of %s', async (language, shown) => {
    const { editor, preview, type } = await openStimulus(stored('prompt', { programming_language: language }))
    expect(preview()).toContain(shown)
    await type('call-0-input-0', '{3, 4}')
    expect(editor.promptConfig.functionCalls.value[0].args).toEqual([[3, 4], 3])
    await type('call-0-input-0', '[5]')
    expect(editor.promptConfig.functionCalls.value[0].args).toEqual([[5], 3])
  })

  it('that are incomplete or wrong block the save where they are', async () => {
    const { at, isBlocked, stateOf, type } = await openStimulus()
    await type('call-0-input-1', 'abc')
    expect(stateOf('stimulus')).toBe('error')
    expect(isBlocked()).toBe(true)
    expect(at('call-0-input-1').classes()).toContain('is-wrong')
    await type('call-0-input-1', '')
    expect(stateOf('stimulus')).toBe('todo')
    expect(isBlocked()).toBe(true)
    await type('call-0-input-1', '3')
    expect(isBlocked()).toBe(false)
  })

  it('need at least one', async () => {
    const { at, isBlocked } = await openStimulus()
    await at('call-0-remove').trigger('click')
    await at('call-0-remove').trigger('click')
    await flushPromises()
    expect(isBlocked()).toBe(true)
    await at('authoring-missing-display_data').trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('call_add')
  })

  it('follow a parameter that is added or removed', async () => {
    const { at, stateOf, valueOf } = await openStimulus()
    await at('signature-edit').trigger('click')
    await at('signature-param-0-remove').trigger('click')
    await flushPromises()
    expect(valueOf('call-0-input-0')).toBe('3')
    expect(at('call-0-input-1').exists()).toBe(false)
    expect(stateOf('stimulus')).toBe('stale')
  })

  it('are copied from tests that students may see, once', async () => {
    const { at, editor, type } = await openStimulus(stored('prompt', {
      display_data: { schema_version: 1, calls: [{ args: [[9], 9], return_value: 18 }] },
    }))
    await at('calls-add').trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('call_1_input_0')
    await at('calls-copy').trigger('click')
    await flushPromises()
    // The blank row is gone and the hidden test is not shown
    expect(editor.promptConfig.functionCalls.value).toEqual([
      { args: [[9], 9], return_value: 18 }, { args: [[1, 2], 3], return_value: 6 },
    ])
    expect(at('calls-copy').attributes('aria-disabled')).toBe('true')
    // A copy: the test stays as it is
    await type('call-1-return', '7')
    expect(editor.testCases.testCases.value[0].expected_output).toBe('6')
  })

  it('are shown to students once they are complete', async () => {
    const { at, preview, type } = await openStimulus()
    await type('call-0-return', '')
    expect(preview()).not.toContain('None')
    expect(preview()).not.toContain('k=3')
    await at('calls-add').trigger('click')
    await type('call-2-input-0', '[7]')
    expect(preview()).not.toContain('None')
    await type('call-0-return', '6')
    expect(preview()).toContain('evens(nums=[1, 2], k=3)')
  })

  it('compute nothing for an input that does not fit', async () => {
    const { at, type } = await openStimulus()
    await type('call-0-return', '')
    await type('call-0-input-0', '[1, 2')
    expect(at('calls-fill').attributes('aria-disabled')).toBe('true')
    await type('call-0-input-0', '[1, 2]')
    expect(at('calls-fill').attributes('aria-disabled')).toBe('false')
  })

  it('get their empty return values from the reference', async () => {
    const { api, at, type, valueOf } = await openStimulus()
    expect(at('calls-fill').attributes('aria-disabled')).toBe('true')
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: false, actual_output: 6 }] })
    await type('call-0-return', '')
    await at('calls-fill').trigger('click')
    await flushPromises()
    expect(api.testProblem.mock.calls[0][0].test_cases).toHaveLength(1)
    expect(api.testProblem.mock.calls[0][0].test_cases[0].inputs).toEqual([[1, 2], 3])
    expect(valueOf('call-0-return')).toBe('6')
    expect(valueOf('call-1-return')).toBe('1')
  })

  it.each(['python', 'java'])('keep None from a function that returns a str (%s)', async (language) => {
    const { api, at, editor, preview, type } = await openStimulus(stored('prompt', {
      programming_language: language,
      function_signature: 'def evens(nums: list[int], k: int) -> str:',
      display_data: { schema_version: 1, calls: [{ args: [[1], 1], return_value: 'None' }] },
    }))
    const none = language === 'python' ? 'None' : 'null'
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: false, actual_output: null }] })
    await type('call-0-return', '')
    await at('calls-fill').trigger('click')
    await flushPromises()
    expect(preview()).toContain(none)
    expect(preview()).not.toMatch(/["']None["']|["']null["']/)
    expect(editor.buildPayload()).toMatchObject({
      display_data: { calls: [{ args: [[1], 1], return_value: null }] },
    })
    // What the author types there is text again
    await type('call-0-return', 'None')
    expect(editor.promptConfig.functionCalls.value[0].return_value).toBe('None')
  })

  it('copy None from a test, not its text', async () => {
    const { at, editor } = await openStimulus(stored('prompt', {
      function_signature: 'def evens(nums: list[int], k: int) -> str:',
      test_cases: [{ id: 1, inputs: [[1], 1], expected_output: null, description: '', is_hidden: false, is_sample: true, order: 0 }],
      display_data: { schema_version: 1, calls: [{ args: [[9], 9], return_value: 'x' }] },
    }))
    await at('calls-copy').trigger('click')
    await flushPromises()
    expect(editor.promptConfig.functionCalls.value[1]).toEqual({ args: [[1], 1], return_value: null })
  })

  it('are not copied again when they are only written differently', async () => {
    const { at, editor, type } = await openStimulus()
    // The first call shows the same values as the first test
    expect(at('calls-copy').attributes('aria-disabled')).toBe('true')
    await type('call-0-input-0', '[1,   2]')
    expect(at('calls-copy').attributes('aria-disabled')).toBe('true')
    await type('call-0-input-0', '[1, 5]')
    expect(at('calls-copy').attributes('aria-disabled')).toBe('false')
    // Two equal tests give one call
    const tests = editor.testCases
    tests.addTestCase(2)
    const added = tests.testCases.value[2]
    tests.updateParameterValue(added, 0, '[1,  2]')
    tests.updateParameterValue(added, 1, '3')
    tests.updateExpected(added, '6')
    await at('calls-copy').trigger('click')
    await flushPromises()
    expect(editor.promptConfig.functionCalls.value).toHaveLength(3)
  })

  it('say when students see a value that has no parameter, without blocking', async () => {
    const calls = [{ args: [[1], 2, 'x'], return_value: 3 }, { args: [[1], 2], return_value: 3 }]
    const { at, editor, isBlocked, stateOf } = await openStimulus(stored('prompt', {
      display_data: { schema_version: 1, calls },
    }))
    expect(at('call-row-0').text()).toContain('"x"')
    expect(at('call-row-1').text()).not.toContain('"x"')
    expect(stateOf('stimulus')).toBe('error')
    expect(isBlocked()).toBe(false)
    expect(editor.buildPayload()).not.toHaveProperty('display_data')
    await at('call-0-remove').trigger('click')
    await flushPromises()
    expect(stateOf('stimulus')).toBe('ok')
  })

  it('may have any number of values for *args', async () => {
    const { stateOf } = await openStimulus(stored('prompt', {
      function_signature: 'def evens(nums, *rest)',
      display_data: { schema_version: 1, calls: [{ args: [[1], 2, 3, 4], return_value: 3 }] },
    }))
    expect(stateOf('stimulus')).toBe('ok')
  })

  it('say why the reference gave no value', async () => {
    const { api, at, type, valueOf } = await openStimulus()
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: false, error: 'boom', actual_output: null }] })
    await type('call-1-return', '')
    await at('calls-fill').trigger('click')
    await flushPromises()
    expect(at('calls-error').text()).toContain('call 2')
    expect(at('calls-error').text()).toContain('boom')
    expect(valueOf('call-1-return')).toBe('')
  })
})

describe('other modes', () => {
  it('a terminal session is written line by line', async () => {
    const { at, editor, isBlocked, preview, type } = await openStimulus()
    await type('stimulus-mode', 'terminal')
    expect(isBlocked()).toBe(true)
    await type('run-0-line-0-text', 'Name?')
    await at('run-0-add').trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('run_0_line_1')
    await type('run-0-line-1-type', 'input')
    await type('run-0-line-1-text', 'Ada')
    expect(preview()).toContain('Name?')
    expect(preview()).toContain('Ada')
    expect(isBlocked()).toBe(false)
    expect(editor.buildPayload()).toMatchObject({
      display_mode: 'terminal',
      display_data: { runs: [{ interactions: [
        { type: 'output', text: 'Name?' }, { type: 'input', text: 'Ada' },
      ] }] },
    })
    await at('run-0-line-0-remove').trigger('click')
    await at('run-0-line-0-remove').trigger('click')
    expect(isBlocked()).toBe(true)
  })

  it('an image needs an address and says when it does not load', async () => {
    const { at, isBlocked, type } = await openStimulus()
    await type('stimulus-mode', 'image')
    expect(isBlocked()).toBe(true)
    await type('authoring-field-image_url', 'cat.png')
    expect(at('authoring-section-stimulus').text()).toContain('not a web address')
    expect(isBlocked()).toBe(true)
    await type('authoring-field-image_url', 'https://example.com/cat.png')
    expect(isBlocked()).toBe(false)
    await at('stimulus-preview').find('img').trigger('error')
    expect(at('stimulus-preview').text()).toContain('does not load')
    // Trying another mode and coming back keeps both
    await type('stimulus-mode', 'function_table')
    expect(at('call-row-1').exists()).toBe(true)
    await type('stimulus-mode', 'image')
    expect((at('authoring-field-image_url').element as HTMLInputElement).value).toContain('cat.png')
  })

  it('a stored problem without an image still saves its other fields', async () => {
    const { isBlocked, stateOf } = await openStimulus(stored('prompt', {
      display_mode: 'image', display_data: {}, image_url: '',
    }))
    expect(stateOf('stimulus')).toBe('empty')
    expect(isBlocked()).toBe(false)
  })
})

it('shows what the server says about the stimulus', async () => {
  const { api, at, editor, type } = await openStimulus()
  api.updateProblem.mockRejectedValue({ details: { display_data: ['Call 1 needs args'] } })
  await type('call-0-return', '9')
  await expect(editor.saveProblem()).rejects.toBeTruthy()
  await flushPromises()
  expect(at('stimulus-error').text()).toBe('Call 1 needs args')
})
