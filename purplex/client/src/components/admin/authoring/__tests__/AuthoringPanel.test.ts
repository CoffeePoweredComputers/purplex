import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import axios from 'axios'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../../../composables/useProgrammingLanguages'
import { FOOT_COMPONENTS, PANE_COMPONENTS, SECTION_COMPONENTS } from '../registry'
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

const WITH_TESTS = ['eipl', 'debug_fix', 'probeable_code', 'probeable_spec'] as const
const KINDS = [...WITH_TESTS, 'refute', 'prompt', 'mcq'] as const

describe('registry', () => {
  it('has a component for each part the types declare', () => {
    for (const { authoring } of TYPES) {
      expect(PANE_COMPONENTS).toHaveProperty(authoring.pane.slot)
      if (authoring.pane.foot) {
        expect(FOOT_COMPONENTS).toHaveProperty(authoring.pane.foot)
      }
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
    if (kind !== 'mcq') {
      await at('signature-edit').trigger('click')
    }
    await open('basics')
    expect(dirty.isDirty.value).toBe(false)

    await at('authoring-save').trigger('click')
    expect(wrapper.emitted('save')).toHaveLength(1)
    await editor.saveProblem()
    expect(api.updateProblem.mock.calls[0][1]).toEqual(before)
  })

  it('shows why the server refuses another language under the selector', async () => {
    const { editor, open, wrapper } = await openPanel('debug_fix', stored('debug_fix'))
    await open('basics')
    editor.languageError.value = 'This problem has 3 student submission(s).'
    await flushPromises()
    expect(wrapper.find('#programming_language ~ [role="alert"]').text()).toBe('This problem has 3 student submission(s).')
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

  it.each([
    ['the function below a helper', 'evens', 'def helper(y):\n    return y\n\ndef evens(nums, k):\n    return helper(k)\n', 'evens'],
    ['a name the reference does not define', 'explain_code', 'def evens(nums, k):\n    return k\n', 'evens'],
  ])('keeps the stored function name: %s', async (_, name, reference, runs) => {
    const { api, editor } = await openPanel('eipl', stored('eipl', {
      function_name: name, reference_solution: reference,
    }))
    api.testProblem.mockResolvedValue({ results: [] })
    await editor.runCode()
    expect(api.testProblem.mock.calls[0][0].function_name).toBe(runs)
    await editor.saveProblem()
    expect(api.updateProblem.mock.calls[0][1].function_name).toBe(name)
  })

  it('names the function of the signature, not a helper, once the code is edited', async () => {
    const { code, editor, at, type } = await openPanel('eipl', stored('eipl', { function_name: 'helper' }))
    await code('reference_solution').setValue('def helper(y):\n    return y\n\ndef evens(nums, k):\n    return k\n')
    expect(editor.buildPayload().function_name).toBe('evens')
    // A name that is not in the code yet does not change what is graded
    await at('signature-edit').trigger('click')
    await type('signature-name', 'count')
    expect(editor.buildPayload().function_name).toBe('helper')
    await at('update-first-line').trigger('click')
    expect(editor.buildPayload().function_name).toBe('count')
  })

  it('a stored signature keeps the type Any through an edit', async () => {
    const { at, editor, type } = await openPanel('eipl', stored('eipl', {
      function_signature: 'def f(x: Any) -> Any:', test_cases: [
        { id: 1, inputs: [1], expected_output: 1, description: '', order: 0 },
      ],
    }))
    await at('signature-edit').trigger('click')
    await type('signature-name', 'identity')
    expect(editor.form.form.function_signature).toBe('def identity(x: Any) -> Any:')
    expect(at('authoring-save').attributes('aria-disabled')).toBe('false')
    expect((at('signature-param-0-type').element as HTMLSelectElement).value).toBe('Any')
    // A new parameter still needs a type
    await at('signature-add').trigger('click')
    await type('signature-param-1-name', 'y')
    expect((at('signature-param-1-type').element as HTMLSelectElement).value).toBe('')
    expect(at('authoring-missing-function_signature').exists()).toBe(true)
    await type('signature-param-1-type', 'int')
    expect(editor.form.form.function_signature).toBe('def identity(x: Any, y: int) -> Any:')
    expect(at('authoring-missing-function_signature').exists()).toBe(false)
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
  it.each(WITH_TESTS)('is written from the signature to a payload (%s)', async (kind) => {
    const { at, code, editor, open, stateOf, type, wrapper } = await openPanel(kind)
    expect(at('authoring-missing-title').exists()).toBe(true)
    await type('authoring-field-title', 'Sum')
    await type('authoring-field-description', 'Add them up')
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
    // Which is not a solution yet
    expect(stateOf('function')).toBe('todo')
    expect(at('authoring-missing-reference_solution').exists()).toBe(true)
    await code('reference_solution').setValue('def summed(nums: list[int]) -> int:\n    return sum(nums)\n')
    expect(stateOf('function')).toBe('ok')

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

  it.each([
    ['python', 'def plus(a: int, b: int) -> int:'],
    ['java', 'public static int plus(int a, int b) {'],
    ['c', 'int plus(int a, int b) {'],
  ])('an untouched stub follows the signature through an incomplete one (%s)', async (language, header) => {
    const { at, code, editor, type } = await openPanel('eipl')
    editor.setProgrammingLanguage(language)
    await type('signature-name', 'add')
    await at('signature-add').trigger('click')
    await type('signature-param-0-name', 'a')
    await type('signature-param-0-type', 'int')
    await type('signature-return', 'int')
    await at('insert-stub').trigger('click')
    await type('signature-name', '')
    await type('signature-name', 'plus')
    await at('signature-add').trigger('click')
    await type('signature-param-1-name', 'b')
    await type('signature-param-1-type', 'int')
    expect(code('reference_solution').element.value).toContain(header)
  })

  it('puts the focus in the code after inserting the stub', async () => {
    const { at, code, type } = await openPanel('eipl')
    expect(at('reference-status').text()).toBe('Complete the signature and a stub appears here.')
    await type('signature-name', 'one')
    await type('signature-return', 'int')
    await at('insert-stub').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(code('reference_solution').element)
    expect(at('reference-status').text()).toContain('This is the stub')
  })

  it('stays in the pane when the button that led there goes away', async () => {
    const { at, type } = await openPanel('eipl')
    await type('signature-name', 'one')
    await type('signature-return', 'int')
    // A browser says that the focus left the pane when it removes the button
    ;(at('insert-stub').element as HTMLElement).click()
    at('authoring-pane').element.dispatchEvent(new FocusEvent('focusout', { bubbles: true }))
    await flushPromises()
    expect(at('authoring-pane').classes()).toContain('current')
    expect(at('authoring-tab-function').attributes('aria-current')).toBe('step')
  })

  it.each([
    ['without its comment', '    pass\n'],
    ['with a comment of the author', '    # First sort them\n    pass'],
  ])('a stub %s follows the signature too', async (_, body) => {
    const { at, code, open, stateOf, type } = await openPanel('eipl', stored('eipl'))
    await code('reference_solution').setValue(`def evens(nums: list[int], k: int) -> int:\n${body}`)
    await at('signature-edit').trigger('click')
    await type('signature-name', 'odds')
    expect(code('reference_solution').element.value)
      .toBe(`def odds(nums: list[int], k: int) -> int:\n${body}`)
    expect(stateOf('function')).toBe('todo')
    expect(at('authoring-missing-reference_solution').exists()).toBe(true)
    await open('basics')
    expect(at('authoring-save').attributes('aria-disabled')).toBe('true')
  })

  it.each([
    ['with its comment', 'def evens(nums: list[int], k: int) -> int:\n    # Write it here\n    pass'],
    ['without it', 'def evens(nums: list[int], k: int) -> int:\n    pass\n'],
  ])('a stored stub %s saves unchanged, and blocks once it is new', async (_, stub) => {
    const { api, at, code, editor, stateOf, type } = await openPanel(
      'eipl', stored('eipl', { reference_solution: stub }),
    )
    const isBlocked = () => at('authoring-save').attributes('aria-disabled') === 'true'
    expect(stateOf('function')).toBe('todo')
    await type('authoring-field-title', 'Another')
    expect(isBlocked()).toBe(false)
    await editor.saveProblem()
    expect(api.updateProblem.mock.calls[0][1].reference_solution).toBe(stub)
    await code('reference_solution').setValue(`${stub}\n\n`)
    expect(isBlocked()).toBe(true)
  })

  it('counts what is missing as the tab does', async () => {
    const { at, open, type, wrapper } = await openPanel('eipl', stored('eipl'))
    const listed = () => at('authoring-missing-test_cases').text()
    const inTab = () => at('authoring-tab-tests').find('.status').text()
    await open('tests')
    await at('tests-add').trigger('click')
    expect(listed()).toBe('Test 3 (3)')
    expect(inTab()).toBe('3 things missing')
    await at('tests-add').trigger('click')
    expect(listed()).toBe('Tests (6)')
    expect(inTab()).toBe('6 things missing')
    // What is wrong comes first, in both
    await type('test-3-input-1', 'x')
    expect(listed()).toBe('Test 4')
    expect(inTab()).toBe('1 problem')
    await at('authoring-save').trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('test_3_input_1')
    expect(wrapper.emitted('save')).toBeUndefined()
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

  it.each([['eipl'], ['prompt']] as const)('is where the Function tab leads (%s)', async (kind) => {
    const { at, code, open } = await openPanel(kind, stored(kind))
    const isCurrent = (section: string) =>
      at(`authoring-tab-${section}`).attributes('aria-current') === 'step'
    await open('function')
    await flushPromises()
    expect(at('authoring-pane').attributes('style')).not.toContain('display: none')
    expect(document.activeElement).toBe(code('reference_solution').element)
    expect(at('authoring-pane').classes()).toContain('current')
    expect([isCurrent('function'), isCurrent('basics')]).toEqual([true, false])

    // Within the pane it stays
    ;(at('signature-edit').element as HTMLElement).focus()
    await flushPromises()
    expect(isCurrent('function')).toBe(true)
    ;(at('authoring-field-title').element as HTMLElement).focus()
    await flushPromises()
    expect(at('authoring-pane').classes()).not.toContain('current')
    expect([isCurrent('function'), isCurrent('basics')]).toEqual([false, true])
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

  it('a failing test is not a finished step, and does not stop a save', async () => {
    const { api, at, open, stateOf } = await openPanel('eipl', stored('eipl'))
    api.testProblem.mockResolvedValue({ results: [
      { isSuccessful: true, actual_output: 6 }, { isSuccessful: false, actual_output: 7 },
    ] })
    await open('tests')
    await at('tests-run').trigger('click')
    await flushPromises()
    expect(stateOf('tests')).toBe('error')
    expect(at('authoring-tab-tests').text()).toContain('1 of 2 fail')
    expect(at('authoring-save-status').text()).toBe('1 tab to check')
    expect(at('authoring-save').attributes('aria-disabled')).toBe('false')
  })

  it('results stay after a save that changed nothing', async () => {
    const { api, at, editor, open, type } = await openPanel('debug_fix', stored('debug_fix'))
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: true }, { isSuccessful: false }] })
    await open('tests')
    // The server gives it back as [1,2]
    await type('test-0-input-0', '[1,  2]')
    await at('tests-run').trigger('click')
    await flushPromises()
    await open('bug')
    await at('bug-check').trigger('click')
    await flushPromises()
    expect(at('bug-check-result').text()).toContain('fails 1 of 2')

    await editor.saveProblem()
    await flushPromises()
    expect(at('bug-check-result').text()).toContain('fails 1 of 2')
    await open('tests')
    expect((at('test-0-input-0').element as HTMLInputElement).value).toBe('[1,2]')
    expect([at('test-0-result').text(), at('test-1-result').text()]).toEqual(['Pass', 'Fail'])
    await type('test-0-input-0', '[1, 3]')
    expect(at('test-0-result').text()).toBe('Not run')
  })

  it('computes nothing for an input that does not fit, until it is corrected', async () => {
    const { api, at, open, type } = await openPanel('eipl', stored('eipl'))
    const valueOf = (id: string) => (at(id).element as HTMLInputElement).value
    await open('tests')
    await type('test-0-expected', '')
    await type('test-0-input-0', '[4, 4, 1, 10')
    expect(at('tests-fill').attributes('aria-disabled')).toBe('true')

    await type('test-1-expected', '')
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: false, actual_output: 0 }] })
    await at('tests-fill').trigger('click')
    await flushPromises()
    expect(api.testProblem.mock.calls[0][0].test_cases).toMatchObject([{ inputs: [[], 0] }])
    expect([valueOf('test-0-expected'), valueOf('test-1-expected')]).toEqual(['', '0'])
    await at('tests-fill-confirm').trigger('click')

    await type('test-0-input-0', '[4, 4, 1, 10]')
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: false, actual_output: 22 }] })
    await at('tests-fill').trigger('click')
    await flushPromises()
    expect(api.testProblem.mock.calls[1][0].test_cases).toMatchObject([{ inputs: [[4, 4, 1, 10], 3] }])
    expect(valueOf('test-0-expected')).toBe('22')
  })

  it.each([
    ['list', '[4, 4', '[4, 4]'], ['List', '[4, 4', '[4, 4]'], ['tuple', '(4, 4', '(4, 4)'], ['dict', '{"a": 4', '{"a": 4}'],
  ])('knows an input that does not fit a plain %s', async (annotation, wrong, right) => {
    const { at, open, type } = await openPanel('eipl', stored('eipl', {
      function_signature: `def evens(nums: ${annotation}, k: int) -> int:`,
      test_cases: [{ id: 1, inputs: ['kept', 3], expected_output: 6, description: '', order: 0 }],
    }))
    await open('tests')
    // A stored value stays, whatever it is
    expect(at('authoring-save').attributes('aria-disabled')).toBe('false')
    await type('test-0-expected', '')
    await type('test-0-input-0', wrong)
    expect(at('tests-fill').attributes('aria-disabled')).toBe('true')
    await type('test-0-input-0', right)
    expect(at('tests-fill').attributes('aria-disabled')).toBe('false')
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

  it('puts in None from a function that returns a str, not the text "None"', async () => {
    const { api, at, editor, open, type } = await openPanel('eipl', stored('eipl', {
      function_signature: 'def evens(nums: list[int], k: int) -> str:',
    }))
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: false, actual_output: null }] })
    await open('tests')
    await type('test-0-expected', '')
    await at('tests-fill').trigger('click')
    await flushPromises()
    await at('tests-fill-confirm').trigger('click')
    await flushPromises()
    expect((at('test-0-expected').element as HTMLInputElement).value).toBe('None')
    // Not the stored value: the server must judge this one
    expect(editor.buildPayload()).toMatchObject({
      test_cases: [{ id: 1, expected_output: null, kept_expected_output: false, kept_inputs: [0, 1] }, { id: 2 }],
    })
  })

  it('says at its row which value of a test the server refuses', async () => {
    const { api, at, editor, open, type } = await openPanel('eipl', stored('eipl'))
    api.updateProblem.mockRejectedValue({
      details: { test_cases: [{}, { expected_output: ['This field may not be null.'] }] },
    })
    await open('tests')
    await type('test-1-expected', '5')
    await expect(editor.saveProblem()).rejects.toBeTruthy()
    await flushPromises()
    expect(at('test-row-1').text()).toContain('Test 2: This field may not be null.')
    expect(at('test-row-0').text()).not.toContain('may not be null')
    expect(at('authoring-section-tests').text()).not.toContain('{')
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
    expect(at('hint-subgoal-headings').exists()).toBe(false)
    await at('hint-subgoal-add').trigger('click')
    expect(at('hint-subgoal-headings').findAll('span').map(heading => heading.text()))
      .toEqual(['Subgoal', 'From', 'To', 'Explanation'])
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

  it.each([
    ['str', 'Ann', 'evens("Ann")'],
    ['str', '42', 'evens("42")'],
    ['str', '"it\'s"', 'evens("it\'s")'],
    ['float', '2.0', 'evens(2.0)'],
    ['bool', 'true', 'evens(True)'],
    ['list[bool]', '[true, false]', 'evens([True, False])'],
    ['tuple', '(1, 2)', 'evens((1, 2))'],
  ])('writes a %s typed as %s in Python: %s', async (declared, typed, call) => {
    const { at, editor, open } = await openPanel('eipl', stored('eipl', {
      function_signature: `def evens(x: ${declared}) -> int:`, test_cases: [],
    }))
    editor.testCases.addTestCase(1)
    await open('hints')
    await at('hint-tab-suggested_trace').trigger('click')
    // Nothing to offer while the test is not filled in
    expect(at('hint-call-from-test').exists()).toBe(false)
    editor.testCases.updateParameterValue(editor.testCases.testCases.value[0], 0, typed)
    await flushPromises()
    await at('hint-call-from-test').trigger('click')
    expect(editor.hints.hints.suggested_trace.content.suggested_call).toBe(call)
  })
})

describe('levels', () => {
  it.each(['eipl', 'probeable_spec'] as const)('says that examples are empty, without blocking (%s)', async (kind) => {
    const { at, open, stateOf, type } = await openPanel(kind, stored(kind, {
      segmentation_enabled: true, segmentation_config: { enabled: true },
    }))
    const status = () => at('authoring-tab-levels').find('.status').text()
    expect([stateOf('levels'), status()]).toEqual(['todo', '2 examples empty'])
    expect(at('authoring-save').attributes('aria-disabled')).toBe('false')
    await open('levels')
    for (const short of ['high', 'line']) {
      await type(`levels-${short}-prompt`, 'It adds them up')
      await at(`levels-${short}-add`).trigger('click')
      await flushPromises()
      const [text] = at(`levels-${short}-segment-0`).findAll('input')
      expect(document.activeElement).toBe(text.element)
      await text.setValue('adds them up')
    }
    expect([stateOf('levels'), status()]).toEqual(['ok', 'On'])
  })

  it('still says that the reference changed when an example is empty', async () => {
    const { at, code, stateOf } = await openPanel('probeable_spec', stored('probeable_spec'))
    expect(stateOf('levels')).toBe('todo')
    await code('reference_solution').setValue(
      'def evens(nums: list[int], k: int) -> int:\n    total = k + sum(nums)\n    return total\n')
    expect(stateOf('levels')).toBe('stale')
    expect(at('authoring-tab-levels').find('.status').text()).toBe('Check: Reference')
    expect(at('authoring-save-status').text()).toContain('2 tabs to check')
  })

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

    // The reference has 5 lines
    await lines.setValue('4-6')
    await flushPromises()
    expect(at('levels-high-segment-0').text()).toContain('lines 1 to 5 only')
    expect(at('authoring-save').attributes('aria-disabled')).toBe('true')
    await lines.setValue('2-4')

    // A save would drop the lines of a segment without a text
    await text.setValue('')
    await flushPromises()
    expect(at('levels-high-segment-0').text()).toContain('Segment 1 needs its text.')
    expect(at('authoring-save').attributes('aria-disabled')).toBe('true')
  })

  it('a stored config with such rows saves as it is until it is edited', async () => {
    const config = { enabled: true, examples: {
      relational: { prompt: 'p', segments: ['', 'all'], code_lines: [[1], [40]] },
      multi_structural: { prompt: '', segments: [], code_lines: [] },
    } }
    const { api, at, editor } = await openPanel('eipl', stored('eipl', {
      segmentation_config: config, segmentation_enabled: true, segmentation_threshold: 3,
    }))
    expect(at('authoring-save').attributes('aria-disabled')).toBe('false')
    await editor.saveProblem()
    expect(api.updateProblem.mock.calls[0][1].segmentation_config).toEqual(config)
    editor.segmentation.setThreshold(4)
    await flushPromises()
    expect(at('authoring-save').attributes('aria-disabled')).toBe('true')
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

describe('text that students do not see', () => {
  it.each([
    ['eipl', true], ['refute', true], ['prompt', true], ['mcq', true],
    ['debug_fix', false], ['probeable_code', false], ['probeable_spec', false],
  ] as const)('the description of %s: %s', async (kind, isUnseen) => {
    const { at } = await openPanel(kind, stored(kind))
    expect(at('basics-description-unseen').exists()).toBe(isUnseen)
  })

  it('the bug hints', async () => {
    const { at, open } = await openPanel('debug_fix', stored('debug_fix'))
    await open('bug')
    expect(at('bug-hints-unseen').text()).toBe('The student page does not show these hints yet.')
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
