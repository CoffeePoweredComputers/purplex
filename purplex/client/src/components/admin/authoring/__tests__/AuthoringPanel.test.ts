import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import axios from 'axios'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../../../composables/useProgrammingLanguages'
import { PANE_COMPONENTS, SECTION_COMPONENTS } from '../registry'
import { openPanel, respond, stored, TYPES } from './panel'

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

const KINDS = ['eipl', 'debug_fix'] as const

describe('registry', () => {
  it('has a component for each part the migrated types declare', () => {
    for (const { authoring } of TYPES) {
      expect(PANE_COMPONENTS).toHaveProperty(authoring.pane.slot)
      for (const tab of authoring.tabs) {
        expect(SECTION_COMPONENTS).toHaveProperty(tab.section)
      }
    }
  })
})

describe('opening a problem', () => {
  it.each(KINDS)('visiting every tab of a stored %s problem changes nothing', async (kind) => {
    const { api, at, dirty, editor, open, wrapper } = await openPanel(kind, stored(kind))
    const before = editor.buildPayload()
    for (const tab of wrapper.findAll('[data-testid^="authoring-tab-"]')) {
      await tab.trigger('click')
      await flushPromises()
    }
    await at('signature-edit').trigger('click')
    await open('basics')
    expect(dirty.isDirty.value).toBe(false)

    await at('authoring-save').trigger('click')
    expect(wrapper.emitted('save')).toHaveLength(1)
    await editor.saveProblem()
    expect(api.updateProblem.mock.calls[0][1]).toEqual(before)
  })

  it.each([
    'def f(a:int,b : List[int]=None)->Optional[int]',
    'def f(a, *args, **kw):',
    '  def f(x: Dict[str, int]) -> bool :',
    'just words',
    '',
  ])('keeps the stored Python signature %j byte for byte', async (signature) => {
    const { at, api, dirty, editor, open } = await openPanel('eipl', stored('eipl', {
      function_signature: signature, test_cases: [],
    }))
    await open('function')
    await flushPromises()
    expect(at('signature-name').exists() || at('signature-replace').exists() || at('signature-edit').exists()).toBe(true)
    expect(dirty.isDirty.value).toBe(false)
    await editor.saveProblem()
    expect(api.updateProblem.mock.calls[0][1].function_signature).toBe(signature)
  })

  it('replaces a signature the form cannot show only when asked', async () => {
    const { at, editor } = await openPanel('eipl', stored('eipl', { function_signature: 'just words' }))
    expect(at('signature-text').text()).toBe('just words')
    await at('signature-replace').trigger('click')
    await flushPromises()
    expect(at('signature-name').exists()).toBe(true)
    expect(editor.form.form.function_signature).not.toBe('just words')
  })
})

describe('a new problem', () => {
  it.each(KINDS)('is written from the signature to a payload (%s)', async (kind) => {
    const { at, code, editor, open, stateOf, type, wrapper } = await openPanel(kind)
    expect(at('authoring-missing-title').exists()).toBe(true)
    await type('authoring-field-title', 'Sum')
    await type('signature-name', 'total')
    await at('signature-add').trigger('click')
    await flushPromises()
    await type('signature-param-0-name', 'nums')
    await type('signature-param-0-type', 'list[int]')
    await type('signature-return', 'int')
    expect(at('signature-text').text()).toBe('def total(nums: list[int]) -> int:')

    await at('insert-stub').trigger('click')
    await flushPromises()
    expect(code('reference_solution').element.value).toContain('def total(nums: list[int]) -> int:')
    // The stub follows the signature until the author writes in it
    await type('signature-name', 'summed')
    expect(code('reference_solution').element.value).toContain('def summed(')

    await open('tests')
    await at('tests-add').trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('test_0_input_0')
    await type('test-0-input-0', '[1, 2]')
    await type('test-0-expected', '3')
    await type('test-0-visibility', 'hidden')

    if (kind === 'debug_fix') {
      expect(stateOf('bug')).toBe('empty')
      await open('bug')
      await code('buggy_code').setValue('def summed(nums):\n    return 0')
      await flushPromises()
      expect(stateOf('bug')).toBe('ok')
    }
    await at('authoring-save').trigger('click')
    expect(wrapper.emitted('save')).toHaveLength(1)
    expect(editor.buildPayload()).toMatchObject({
      title: 'Sum',
      function_name: 'summed',
      function_signature: 'def summed(nums: list[int]) -> int:',
      test_cases: [{ inputs: [[1, 2]], expected_output: 3, is_hidden: true, is_sample: false }],
    })
  })

  it('a blocked Save sends nothing and goes to what is missing', async () => {
    const { at, open, wrapper } = await openPanel('debug_fix')
    await open('tests')
    expect(at('authoring-save').attributes('aria-disabled')).toBe('true')
    expect(at('authoring-missing-more').text()).toBe('+3 more')
    await at('authoring-save').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('save')).toBeUndefined()
    expect(at('authoring-section-basics').exists()).toBe(true)
    expect(document.activeElement?.id).toBe('title')

    await at('authoring-missing-function_signature').trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('signature_name')
  })
})

describe('the pane', () => {
  it('hides and comes back with the focus', async () => {
    const { at } = await openPanel('eipl', stored('eipl'))
    await at('authoring-pane-hide').trigger('click')
    await flushPromises()
    expect(at('authoring-pane').attributes('style')).toContain('display: none')
    expect(document.activeElement).toBe(at('authoring-pane-show').element)
    await at('authoring-pane-show').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(at('authoring-pane-hide').element)
  })

  it('offers to update a first line that no longer fits', async () => {
    const { at, code, stateOf, type } = await openPanel('eipl', stored('eipl'))
    await at('signature-edit').trigger('click')
    await type('signature-param-1-name', 'start')
    expect(stateOf('function')).toBe('stale')
    await at('update-first-line').trigger('click')
    await flushPromises()
    expect(code('reference_solution').element.value).toBe(
      'def evens(nums: list[int], start: int) -> int:\n    total = k\n    for n in nums:\n        total += n\n    return total\n',
    )
    expect(stateOf('function')).toBe('ok')
  })

  it('a parameter added or removed keeps the other test values', async () => {
    const { at, editor, open, stateOf } = await openPanel('eipl', stored('eipl'))
    await at('signature-edit').trigger('click')
    await at('signature-param-0-remove').trigger('click')
    await flushPromises()
    expect(editor.testCases.testCases.value.map(row => editor.testCases.getParameterDisplayValue(row, 0)))
      .toEqual(['3', '0'])
    expect(stateOf('tests')).toBe('stale')
    await open('tests')
    await at('authoring-still-right').trigger('click')
    await flushPromises()
    expect(stateOf('tests')).not.toBe('stale')
  })

  it('uses the names and types of Java', async () => {
    const { at, wrapper } = await openPanel('debug_fix', stored('debug_fix', { programming_language: 'java' }))
    expect(at('signature-text').text()).toBe('public static int evens(int[] nums, int k)')
    await at('signature-edit').trigger('click')
    expect(at('signature-param-0-type').findAll('option').map(option => option.text())).toContain('int[]')
    expect(wrapper.find('#reference_solution textarea').attributes('data-placeholder'))
      .toContain('public static int evens(int[] nums, int k) {')
  })
})

describe('tests', () => {
  it('writes the flags of a test only when the author chooses', async () => {
    const { at, editor, open, type } = await openPanel('eipl', stored('eipl'))
    await open('tests')
    expect((at('test-1-visibility').element as HTMLSelectElement).value).toBe('hidden')
    expect(editor.testCases.testCases.value[1]).toMatchObject({ is_hidden: true, is_sample: true })
    await type('test-1-visibility', 'visible')
    expect(editor.testCases.testCases.value[1]).toMatchObject({ is_hidden: false, is_sample: false })
  })

  it('shows a result until the test or the code changes', async () => {
    const { api, at, open, type } = await openPanel('eipl', stored('eipl'))
    api.testProblem.mockResolvedValue({ results: [
      { isSuccessful: true, actual_output: 6 }, { isSuccessful: false, actual_output: 7 },
    ] })
    await open('tests')
    await at('tests-run').trigger('click')
    await flushPromises()
    expect(at('test-0-result').text()).toBe('Pass')
    expect(at('test-row-1').text()).toContain('The reference returned 7.')
    await type('test-0-expected', '8')
    expect(at('test-0-result').text()).toBe('Not run')
    expect(at('test-1-result').text()).toBe('Fail')
  })

  it('puts computed values in only when they are confirmed', async () => {
    const { api, at, editor, open, type } = await openPanel('eipl', stored('eipl'))
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: false, actual_output: 6 }] })
    await open('tests')
    await type('test-0-expected', '')
    await at('tests-fill').trigger('click')
    await flushPromises()
    expect(api.testProblem.mock.calls[0][0].test_cases).toHaveLength(1)
    expect((at('test-0-expected').element as HTMLInputElement).value).toBe('6')
    expect(at('authoring-save').attributes('aria-disabled')).toBe('true')
    await at('tests-fill-confirm').trigger('click')
    await flushPromises()
    expect(at('authoring-save').attributes('aria-disabled')).toBe('false')
    expect(editor.testCases.getExpectedDisplay(editor.testCases.testCases.value[0])).toBe('6')
  })
})

describe('hints', () => {
  it.each([['python', 3], ['java', 2], ['c', 2]])('%s has %i kinds', async (language, count) => {
    const { at, editor, open, wrapper } = await openPanel('eipl', stored('eipl', { programming_language: language }))
    await open('hints')
    expect(wrapper.findAll('[data-testid^="hint-tab-"]')).toHaveLength(count)
    // A kind left open from Python is not shown in a language without it
    editor.hints.openTab('suggested_trace')
    await flushPromises()
    expect(at('hint-call').exists()).toBe(language === 'python')
  })

  it('lights the lines a focused row is about', async () => {
    const { at, code, open, type } = await openPanel('eipl', stored('eipl'))
    await open('hints')
    // Not the types, the function's own name or a name used once
    expect(at('authoring-section-hints').findAll('.name').map(name => name.text()))
      .toEqual(['nums', 'k', 'total', 'n'])
    await at('hint-mapping-add').trigger('click')
    await flushPromises()
    const row = at('hint-mapping-0')
    await row.find('input').setValue('total')
    await flushPromises()
    expect(code('reference_solution').attributes('data-markers')).toBe('[2,4,5]')
    expect(at('authoring-missing-variable_fade').exists()).toBe(true)
    await row.findAll('input')[1].setValue('x')

    await at('hint-tab-subgoal_highlight').trigger('click')
    expect(code('reference_solution').attributes('data-markers')).toBe('[]')
    await at('hint-subgoal-add').trigger('click')
    await flushPromises()
    const inputs = at('hint-subgoal-0').findAll('input')
    await inputs[1].setValue('3')
    await inputs[2].setValue('4')
    await flushPromises()
    expect(code('reference_solution').attributes('data-markers')).toBe('[3,4]')
    expect(at('authoring-missing-subgoal_highlight').exists()).toBe(true)
    await inputs[0].setValue('Add up')
    await flushPromises()
    expect(at('authoring-missing-subgoal_highlight').exists()).toBe(false)
    await type('hint-subgoal_highlight-attempts', '2')
  })

  it('takes a call from the first test', async () => {
    const { at, editor, open } = await openPanel('eipl', stored('eipl'))
    await open('hints')
    await at('hint-tab-suggested_trace').trigger('click')
    await at('hint-call-from-test').trigger('click')
    expect(editor.hints.hints.suggested_trace.content.suggested_call).toBe('evens([1,2], 3)')
  })
})

describe('levels', () => {
  it('keeps what is typed as code lines and says when it is none', async () => {
    const { at, editor, open } = await openPanel('eipl', stored('eipl'))
    await open('levels')
    await at('levels-enabled').setValue(true)
    await at('levels-high-add').trigger('click')
    await flushPromises()
    const [text, lines] = at('levels-high-segment-0').findAll('input')
    await text.setValue('adds up')
    await lines.setValue('2-')
    await flushPromises()
    expect((lines.element as HTMLInputElement).value).toBe('2-')
    expect(at('authoring-missing-segmentation_config').exists()).toBe(true)
    await lines.setValue('2-4')
    await flushPromises()
    expect(at('authoring-missing-segmentation_config').exists()).toBe(false)
    expect(editor.segmentation.config.examples.relational.code_lines[0]).toEqual([2, 3, 4])
  })
})

describe('bug', () => {
  it('says whether the tests catch the bug', async () => {
    const { api, at, code, open } = await openPanel('debug_fix', stored('debug_fix'))
    await open('bug')
    expect(code('buggy_code').attributes('data-markers')).toBe('[1,2]')
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: true }, { isSuccessful: true }] })
    await at('bug-check').trigger('click')
    await flushPromises()
    expect(api.testProblem.mock.calls[0][0].reference_solution).toContain('return k')
    expect(at('bug-check-result').text()).toContain('passes all 2 tests')
    // Advice only
    expect(at('authoring-save').attributes('aria-disabled')).toBe('false')
    await code('buggy_code').setValue('def evens(nums, k):\n    return 1')
    await flushPromises()
    expect(at('bug-check-result').text()).toContain('Check again')
  })

  it('refuses buggy code that is the reference', async () => {
    const problem = stored('debug_fix')
    const { at, code, open } = await openPanel('debug_fix', problem)
    await open('bug')
    await code('buggy_code').setValue(problem.reference_solution)
    await flushPromises()
    expect(at('authoring-missing-buggy_code').exists()).toBe(true)
  })
})

describe('the server refuses a save', () => {
  it('shows its message on the field until the field changes', async () => {
    const { api, at, editor, type } = await openPanel('eipl', stored('eipl'))
    api.updateProblem.mockRejectedValue({ details: { title: ['Too short.'] } })
    await expect(editor.saveProblem()).rejects.toBeTruthy()
    await flushPromises()
    expect(at('authoring-section-basics').text()).toContain('Too short.')
    await type('authoring-field-title', 'Longer')
    expect(at('authoring-section-basics').text()).not.toContain('Too short.')
  })
})
