/**
 * The probe call line and Refute's inputs in Java and C problems, and the
 * Python spellings (True, False, None) beside them.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import { parseInputValue } from '../probeArgs'
import { starterCode } from '../starterCode'
import { useProbeState } from '../useProbeState'
import ProbePanel from '../ProbePanel.vue'
import ProbeableCodeInput from '../../ProbeableCodeInput.vue'
import RefuteInput from '../../RefuteInput.vue'
import type { ActivityProblem } from '../../../types'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../../../../composables/useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../../../../test/languageMetadata'
import { withSetup } from '../../../../../test/setup'

vi.mock('axios')

const STATUS = { can_probe: true, mode: 'explore', remaining: null }

beforeEach(async () => {
  resetProgrammingLanguagesCache()
  vi.mocked(axios.get).mockImplementation((url: string) =>
    Promise.resolve({ data: url.includes('programming-languages') ? LANGUAGE_METADATA : STATUS })
  )
  await loadProgrammingLanguages()
})

afterEach(() => {
  vi.clearAllMocks()
  resetProgrammingLanguagesCache()
})

describe.each(['java', 'c'])('parseInputValue: %s', (language) => {
  it.each([
    ['5', 'int', 5],
    ['-2147483648', 'int', -2147483648],
    ['2147483647', 'int', 2147483647],
    ['1.5', 'float', 1.5],
    ['2', 'float', 2],
    ['3000000000', 'float', 3000000000],
    ['true', 'bool', true],
    ['"hi"', 'str', 'hi'],
    ['hi there', 'str', 'hi there'],
    ['{1, 2}', 'list[int]', [1, 2]],
    ['[1, 2]', 'list[int]', [1, 2]],
    ['{1, 2.5}', 'list[float]', [1, 2.5]],
    ['{true}', 'list[bool]', [true]],
    ['{"a", "b"}', 'list[str]', ['a', 'b']],
    ['{}', 'list[str]', []],
    // No declared type: any literal, else the text
    ['{1, 2}', '', [1, 2]],
    ['true', '', true],
    ['3000000000', '', 3000000000],
    ['hello', '', 'hello'],
  ])('%s as %j', (text, type, expected) => {
    expect(parseInputValue(text, type, language)).toEqual({ value: expected, error: null })
  })

  it.each([
    ['2147483648', 'int', 'intRange'],
    ['-2147483649', 'int', 'intRange'],
    ['{1, 2147483648}', 'list[int]', 'intRange'],
    ['99999999999999999999', '', 'intRange'],
    ['1.0', 'int', 'int'],
    ['true', 'int', 'int'],
    ['010', 'int', 'int'],
    ['true', 'float', 'float'],
    ['"1.5"', 'float', 'float'],
    ['True', 'bool', 'bool'],
    ['1', 'bool', 'bool'],
    ["'hi'", 'str', 'singleQuotes'],
    ["'open", 'str', 'singleQuotes'],
    ["'hi'", '', 'singleQuotes'],
    ['"open', 'str', 'literal'],
    ['null', 'str', 'literal'],
    ['5', 'list[int]', 'list'],
    ['(1, 2)', 'list[int]', 'list'],
    ['{1, 2', '', 'literal'],
    ['{{1}}', '', 'literal'],
    ['null', '', 'literal'],
    ['NULL', '', 'literal'],
  ])('%s as %j is refused: %s', (text, type, error) => {
    expect(parseInputValue(text, type, language).error).toBe(error)
  })

  it('names the item type as the language writes it', () => {
    const item = language === 'java' ? 'String' : 'char*'
    expect(parseInputValue('{1}', 'list[str]', language)).toMatchObject({ error: 'listItems', errorParams: { kind: item } })
    expect(parseInputValue('{1.5}', 'list[int]', language)).toMatchObject({ error: 'listItems', errorParams: { kind: 'int' } })
    expect(parseInputValue('{{1}}', 'list[int]', language).error).toBe('listItems')
  })
})

describe('parseInputValue: Python with a language given', () => {
  it.each([null, undefined, 'python'])('is unchanged for %s', (language) => {
    expect(parseInputValue('2147483648', 'int', language)).toEqual({ value: 2147483648, error: null })
    expect(parseInputValue("'hi'", 'str', language)).toEqual({ value: 'hi', error: null })
    expect(parseInputValue('True', 'bool', language)).toEqual({ value: true, error: null })
    expect(parseInputValue('{1, 2}', 'dict', language).error).toBe('dict')
    expect(parseInputValue('None', '', language)).toEqual({ value: null, error: null })
  })
})

function probeProblem(language: string | undefined, signature: string, extra: Record<string, unknown> = {}): ActivityProblem {
  return {
    slug: 'p',
    problem_type: 'probeable_code',
    programming_language: language,
    probe_config: { function_signature: signature, function_name: 'f', ...extra },
  } as unknown as ActivityProblem
}

describe('useProbeState by language', () => {
  const SIGNATURE = 'def f(xs: list[int], label: str, on: bool) -> str:'

  it.each(['java', 'c'])('sends JSON values and shows the call and result in %s', async (language) => {
    vi.mocked(axios.post).mockResolvedValue({ data: { success: true, result: ['a"b'] } })
    const state = withSetup(() => useProbeState(probeProblem(language, SIGNATURE)))
    await flushPromises()
    state.setArgsLine(String.raw`{1, 2}, "a, \"b\"", true`)
    expect(state.inputErrors.value).toEqual({})
    await state.executeProbe()
    const input = { xs: [1, 2], label: 'a, "b"', on: true }
    expect(axios.post).toHaveBeenCalledWith('/api/problems/p/probe/', { input })
    expect(state.formatFunctionCall(state.probeHistory.value[0].input)).toBe(String.raw`f({1, 2}, "a, \"b\"", true)`)
    expect(state.formatOutput(['a"b'])).toBe(String.raw`{"a\"b"}`)
    expect(state.formatOutput(true)).toBe('true')
    // [1, 2] is the same call as {1, 2}
    state.setArgsLine(String.raw`[1, 2], "a, \"b\"", true`)
    expect(state.isDuplicate.value).toBe(true)
  })

  it('explains errors in the problem\'s language', async () => {
    const state = withSetup(() => useProbeState(probeProblem('java', SIGNATURE)))
    await flushPromises()
    state.setArgsLine(`5, 'x', True`)
    expect(state.inputErrors.value).toEqual({
      xs: 'Must be an array, e.g. {1, 2, 3}',
      label: 'Use double quotes for a Java string, e.g. "abc"',
      on: 'Must be true or false',
    })
    state.setArgsLine('{1.5}, x, true')
    expect(state.inputErrors.value).toEqual({ xs: 'Every item must be int, e.g. {1, 2, 3}' })
    state.setArgsLine('{2147483648}, x, true')
    expect(state.inputErrors.value).toEqual({ xs: 'Must be between -2147483648 and 2147483647' })
    expect(state.hasValidInputs.value).toBe(false)
  })

  it('names the booleans of Python in its message', async () => {
    const state = withSetup(() => useProbeState(probeProblem('python', 'def f(on: bool) -> bool:')))
    await flushPromises()
    state.setArgsLine('5')
    expect(state.inputErrors.value).toEqual({ on: 'Must be True or False' })
  })

  it.each([
    ['java', 'list[str]', `{'a'}`, 'Must be an array, e.g. {"a", "b"}'],
    ['java', 'list[str]', '{1}', 'Every item must be String, e.g. {"a", "b"}'],
    ['c', 'list[str]', '{1}', 'Every item must be char*, e.g. {"a", "b"}'],
    ['c', 'list[bool]', '1', 'Must be an array, e.g. {true, false}'],
    ['java', 'list[float]', '{true}', 'Every item must be double, e.g. {1.5, 2.0}'],
  ])('%s: the example for %s has its item type', async (language, type, text, message) => {
    const state = withSetup(() => useProbeState(probeProblem(language, `def f(xs: ${type}) -> int:`)))
    await flushPromises()
    state.setArgsLine(text)
    expect(state.inputErrors.value).toEqual({ xs: message })
  })

  it('writes Python values and messages in Python', async () => {
    const state = withSetup(() => useProbeState(probeProblem(undefined, 'def f(xs: list[int], s: str)')))
    await flushPromises()
    expect(state.formatFunctionCall({ xs: [1, 2], s: 'é' })).toBe('f([1,2], "é")')
    expect(state.formatOutput(null)).toBe('None')
    expect(state.formatOutput(true)).toBe('True')
    expect(state.formatOutput([false, null, 'é'])).toBe('[False,None,"é"]')
    expect(state.formatOutput({ a: true })).toBe('{"a":True}')
    expect(state.formatFunctionCall({ on: true })).toBe('f(True)')
    state.setArgsLine(`5, 'x`)
    expect(state.inputErrors.value).toEqual({
      xs: 'Must be a list, e.g. [1, 2, 3]',
      s: 'Not a valid Python value',
    })
    state.setArgsLine(`[99999999999999999999], x`)
    expect(state.inputErrors.value.xs).toBe('Whole number is too large (at most 15 digits)')
  })
})

describe('ProbePanel placeholder by language', () => {
  const params = [{ name: 'xs', type: 'list[int]' }, { name: 's', type: 'str' }, { name: 'untyped', type: '' }]
  it.each([
    ['java', 'int[] xs, String s, untyped'],
    ['c', 'int xs[], char* s, untyped'],
    ['python', 'xs: list[int], s: str, untyped'],
    [undefined, 'xs: list[int], s: str, untyped'],
  ])('%s', (language, expected) => {
    const wrapper = mount(ProbePanel, {
      props: {
        functionName: 'f', probeStatusClass: '', probeCountDisplay: '', probeParams: params, argsLine: '',
        lineError: null, canProbe: true, isExecuting: false, hasValidInputs: false, inputErrors: {},
        probeHistory: [], probeError: null, isDuplicate: false, cachedResult: null,
        formatFunctionCall: () => '', formatOutput: () => '', language,
      },
    })
    expect(wrapper.find('#probe-args').attributes('data-placeholder')).toBe(expected)
  })
})

describe('ProbePanel result', () => {
  const mountPanel = (language: string, output: unknown) => {
    vi.mocked(axios.post).mockResolvedValue({ data: { success: true, result: output } })
    return mount(ProbeableCodeInput, {
      props: { problem: probeProblem(language, 'def f(x: int) -> str:'), modelValue: 'x' },
      global: { stubs: { Editor: true } },
    })
  }
  async function type(wrapper: ReturnType<typeof mountPanel>, text: string) {
    const line = wrapper.find('#probe-args')
    line.element.textContent = text
    await line.trigger('input')
  }

  it.each([['java', null, 'null'], ['python', null, 'None'], ['java', 'a', '"a"']])(
    'shows what the %s call in the line returned (%j), and nothing for another call',
    async (language, output, shown) => {
      const wrapper = mountPanel(language, output)
      await flushPromises()
      await type(wrapper, '1')
      await wrapper.find('.probe-btn').trigger('click')
      await flushPromises()
      expect(wrapper.find('.fn-result').text()).toBe(shown)
      await type(wrapper, '2')
      expect(wrapper.find('.fn-result').text()).toBe('?')
      await type(wrapper, '1')
      expect(wrapper.find('.fn-result').text()).toBe(shown)
      // No answer beside an empty line: it would read as the answer to an empty call
      await type(wrapper, '')
      expect(wrapper.find('.fn-result').text()).toBe('?')
    },
  )

  it('after a reload, shows an earlier answer only with its question', async () => {
    vi.mocked(axios.get).mockResolvedValue({
      data: { history: [{ input: { x: 9 }, output: true, timestamp: '' }] },
    })
    const wrapper = mountPanel('python', true)
    await flushPromises()
    expect(wrapper.find('.fn-result').text()).toBe('?')
    expect(wrapper.find('.history-btn').text()).toContain('1')
    await type(wrapper, '9')
    expect(wrapper.find('.fn-result').text()).toBe('True')
  })
})

describe('ProbeableCodeInput by language', () => {
  const SIGNATURE = 'def f(xs: list[int]) -> bool:'
  const mountInput = (problem: ActivityProblem, modelValue = '') =>
    mount(ProbeableCodeInput, {
      props: { problem, modelValue },
      global: { stubs: { Editor: true, ProbePanel: true } },
    })

  it.each([
    ['java', 'public static boolean f(int[] xs) {\n    // write your code here\n}'],
    ['c', 'bool f(const int* xs, int xs_len) {\n    // write your code here\n}'],
  ])('starts %s from the typed function, in its Ace mode', (language, starter) => {
    const problem = probeProblem(language, SIGNATURE)
    const wrapper = mountInput(problem)
    expect(wrapper.emitted('update:modelValue')).toEqual([[starter]])
    expect(wrapper.findComponent({ name: 'Editor' }).props('language')).toBe(language)
    expect(starterCode(problem, () => 'write your code here')).toBe(starter)
  })

  it('waits for the language metadata', async () => {
    resetProgrammingLanguagesCache()
    const wrapper = mountInput(probeProblem('java', SIGNATURE))
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    await loadProgrammingLanguages()
    await flushPromises()
    expect(wrapper.emitted('update:modelValue')).toHaveLength(1)
  })

  it('never replaces the student\'s code, and inserts the next problem\'s starter', async () => {
    const wrapper = mountInput(probeProblem('java', SIGNATURE), 'int mine;')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    await wrapper.setProps({
      modelValue: '',
      problem: { ...probeProblem('java', 'def g() -> int:'), slug: 'next' },
    })
    expect(wrapper.emitted('update:modelValue')).toEqual([
      ['public static int g() {\n    // write your code here\n}'],
    ])
  })

  it.each([
    ['Python', probeProblem('python', SIGNATURE)],
    ['no language', probeProblem(undefined, SIGNATURE)],
    ['no signature', probeProblem('java', null as unknown as string)],
  ])('starts empty for %s', (_label, problem) => {
    expect(mountInput(problem).emitted('update:modelValue')).toBeUndefined()
  })
})

describe('RefuteInput', () => {
  function refute(language: string | undefined, params: { name: string; type: string }[]): ActivityProblem {
    return {
      slug: 'r',
      problem_type: 'refute',
      programming_language: language,
      display_config: { claim_text: 'c', function_name: 'f', function_signature: 'def f() -> int:' },
      input_config: { parameters: params },
    } as unknown as ActivityProblem
  }
  const PARAMS = [{ name: 'xs', type: 'list[int]' }, { name: 'ok', type: 'bool' }]

  async function attempt(problem: ActivityProblem, values: Record<string, string>) {
    const wrapper = mount(RefuteInput, { props: { problem, modelValue: '' } })
    for (const [name, text] of Object.entries(values)) {
      await wrapper.find(`#param-${name}`).setValue(text)
    }
    await wrapper.find('.test-btn').trigger('click')
    await flushPromises()
    return wrapper
  }

  it.each(['java', 'c'])('takes %s literals and shows the attempt in them', async (language) => {
    vi.mocked(axios.post).mockResolvedValue({ data: { success: true, result: [1, 2], claim_disproven: true } })
    const wrapper = await attempt(refute(language, PARAMS), { xs: '{1, 2}', ok: 'false' })
    expect(axios.post).toHaveBeenCalledWith('/api/problems/r/test-counterexample/', { input: { xs: [1, 2], ok: false } })
    expect(wrapper.find('#param-xs').attributes('placeholder')).toBe('int[]')
    expect(wrapper.find('.attempt-call').text()).toBe('f({1, 2}, false)')
    expect(wrapper.find('.attempt-result').text()).toBe('{1, 2}')
    expect(wrapper.find('.submit-button').text()).toBe('Submit f({1, 2}, false) as counterexample')
    await wrapper.find('.submit-button').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.slice(-1)).toEqual([['{"xs":[1,2],"ok":false}']])
    expect(wrapper.emitted('submit')).toHaveLength(1)
  })

  it.each([
    [undefined, '[1, 2]', 'False'],
    ['java', '{1, 2}', 'false'],
    ['c', '{1, 2}', 'false'],
  ])('starts with a stored counterexample as %s literals', (language, xs, ok) => {
    const wrapper = mount(RefuteInput, {
      props: { problem: refute(language, PARAMS), modelValue: '{"xs":[1,2],"ok":false}' },
    })
    const value = (id: string) => (wrapper.find(id).element as HTMLInputElement).value
    expect([value('#param-xs'), value('#param-ok')]).toEqual([xs, ok])
  })

  it('takes a stored counterexample that arrives later, unless something is typed', async () => {
    const value = (w: ReturnType<typeof mount>, id: string) => (w.find(id).element as HTMLInputElement).value
    const stored = '{"xs":[1,2],"ok":false}'
    const empty = mount(RefuteInput, { props: { problem: refute('java', PARAMS), modelValue: '' } })
    await empty.setProps({ modelValue: stored })
    expect([value(empty, '#param-xs'), value(empty, '#param-ok')]).toEqual(['{1, 2}', 'false'])

    const started = mount(RefuteInput, { props: { problem: refute('java', PARAMS), modelValue: '' } })
    await started.find('#param-xs').setValue('{9}')
    await started.setProps({ modelValue: stored })
    expect([value(started, '#param-xs'), value(started, '#param-ok')]).toEqual(['{9}', ''])
  })

  it.each(['', 'not json', '3', '{"xs":[1,2]}'])('leaves the inputs alone for %j', (modelValue) => {
    const wrapper = mount(RefuteInput, { props: { problem: refute('java', PARAMS), modelValue } })
    const values = wrapper.findAll('.param-input').map(i => (i.element as HTMLInputElement).value)
    expect(values).toEqual(['', ''])
  })

  it('shows no result beside arguments it does not belong to', async () => {
    vi.mocked(axios.post).mockResolvedValue({ data: { success: true, result: null, claim_disproven: true } })
    const wrapper = await attempt(refute('java', PARAMS), { xs: '{1, 2}', ok: 'false' })
    expect(wrapper.find('.fn-result').text()).toBe('null')
    expect(wrapper.find('.fn-result').classes()).toContain('is-disproven')
    await wrapper.find('#param-ok').setValue('true')
    expect(wrapper.find('.fn-result').text()).toBe('?')
    expect(wrapper.find('.fn-result').classes()).not.toContain('is-disproven')
    await wrapper.find('#param-ok').setValue('false')
    expect(wrapper.find('.fn-result').text()).toBe('null')
  })

  it('shows Python attempts as before', async () => {
    vi.mocked(axios.post).mockResolvedValue({ data: { success: true, result: null, claim_disproven: false } })
    const wrapper = await attempt(refute(undefined, PARAMS), { xs: '[1, 2]', ok: 'True' })
    expect(axios.post).toHaveBeenCalledWith('/api/problems/r/test-counterexample/', { input: { xs: [1, 2], ok: true } })
    expect(wrapper.find('#param-xs').attributes('placeholder')).toBe('list[int]')
    expect(wrapper.find('.attempt-call').text()).toBe('f(xs=[1,2], ok=True)')
    expect(wrapper.find('.attempt-result').text()).toBe('None')
  })

  it('names the Python counterexample on the submit button', async () => {
    vi.mocked(axios.post).mockResolvedValue({ data: { success: true, result: 0, claim_disproven: true } })
    const wrapper = await attempt(refute(undefined, PARAMS), { xs: '[]', ok: 'True' })
    expect(wrapper.find('.submit-button').text()).toBe('Submit f(xs=[], ok=True) as counterexample')
  })

  it.each([
    ['java', '{2147483648}', 'xs: Must be between -2147483648 and 2147483647'],
    ['c', '7', 'xs: Must be an array, e.g. {1, 2, 3}'],
    // The old parser sent "[1, x" as a string and cut 5.7 down to 5
    ['python', '[1, x', 'xs: Must be a list, e.g. [1, 2, 3]'],
  ])('reports a bad %s value and does not send it', async (language, text, message) => {
    const wrapper = await attempt(refute(language, PARAMS), { xs: text, ok: 'true' })
    expect(axios.post).not.toHaveBeenCalled()
    expect(wrapper.find('.param-errors').text()).toBe(message)
    expect(wrapper.find('#param-xs').attributes('aria-invalid')).toBe('true')
    expect(wrapper.find('.test-btn').attributes('disabled')).toBeDefined()
  })

  it('reads parameters from the signature without splitting dict[str, int]', () => {
    const problem = refute(undefined, [])
    problem.display_config = { function_signature: 'f(m: dict[str, int], n: int) -> int' } as never
    const wrapper = mount(RefuteInput, { props: { problem, modelValue: '' } })
    expect(wrapper.findAll('.param-name').map(p => p.text())).toEqual(['m', 'n'])
  })
})
