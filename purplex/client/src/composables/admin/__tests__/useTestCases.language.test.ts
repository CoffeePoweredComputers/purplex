import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import axios from 'axios'
import { withSetup } from '../../../test/setup'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../../test/languageMetadata'
import { useTestCases } from '../useTestCases'
import type { FunctionParameter } from '../useFunctionSignature'
import type { TestCaseDisplay } from '../../../types'

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}))

function param(type: string): FunctionParameter {
  return {
    name: 'p',
    type,
    simplifiedType: type.toLowerCase().split('[')[0],
    typeSpec: { type },
  }
}

function makeCase(inputs: unknown[], expected_output: unknown): TestCaseDisplay {
  return {
    inputs,
    expected_output,
    description: '',
    is_hidden: false,
    is_sample: true,
    order: 0,
    error: null,
  } as TestCaseDisplay
}

function setup(language: string | null) {
  const languageRef = ref<string | null>(language)
  const tc = withSetup(() => useTestCases({ language: languageRef }))
  return { tc, languageRef }
}

describe('useTestCases in a language other than Python', () => {
  beforeEach(async () => {
    resetProgrammingLanguagesCache()
    vi.mocked(axios.get).mockResolvedValue({ data: LANGUAGE_METADATA })
    await loadProgrammingLanguages()
  })

  afterEach(() => {
    resetProgrammingLanguagesCache()
  })

  it('reports an int outside 32 bits, naming the language', () => {
    const { tc } = setup('java')
    const big = makeCase(['3000000000'], '2147483648')
    expect(tc.getParameterValidationError(big, 0, [param('int')])).toBe(
      '3000000000 does not fit a Java int (-2147483648 to 2147483647).',
    )
    expect(tc.getOutputValidationError(big, 'int')).toBe(
      '2147483648 does not fit a Java int (-2147483648 to 2147483647).',
    )
    expect(tc.getParameterValidationError(makeCase(['2147483647'], ''), 0, [param('int')])).toBeNull()
  })

  it('reports an out-of-range array element in C', () => {
    const { tc } = setup('c')
    const testCase = makeCase(['[1, -2147483649]'], '')
    expect(tc.getParameterValidationError(testCase, 0, [param('list[int]')])).toBe(
      '-2147483649 does not fit a C int (-2147483648 to 2147483647).',
    )
  })

  it('reports nested arrays and null', () => {
    const { tc } = setup('java')
    const nested = makeCase(['[[1, 2], [3]]'], '')
    const nestedError = tc.getParameterValidationError(nested, 0, [param('list[int]')])
    expect(nestedError).not.toBeNull()
    expect(tc.getOutputValidationError(makeCase([], '["a", null]'), 'list[str]')).toBe(
      'Java test values cannot be None or null.',
    )
  })

  it('keeps Python messages and limits unchanged', () => {
    const { tc } = setup(null)
    const big = makeCase(['3000000000'], '[[1], [2]]')
    expect(tc.getParameterValidationError(big, 0, [param('int')])).toBeNull()
    expect(tc.getParameterPlaceholder('bool')).toBe('true')
    expect(tc.getParameterPlaceholder('str')).toBe('hello world')
    expect(tc.getTypeLabel('list[int]')).toBe('list[int]')
  })

  it('uses the language\'s type names and value placeholders', () => {
    const { tc } = setup('java')
    expect(tc.getTypeLabel('list[str]')).toBe('String[]')
    expect(tc.getParameterPlaceholder('list[bool]')).toBe('[true, false]')
    expect(tc.getOutputPlaceholder('str')).toBe('"hello"')
    expect(tc.getParameterTypeInfo(makeCase(['true'], ''), 0, [param('bool')])).toContain('Expected: boolean')
  })

  it('names the language\'s type when a value has the wrong type', () => {
    const { tc } = setup('java')
    expect(tc.getParameterValidationError(makeCase(['5'], ''), 0, [param('bool')])).toBe(
      'Expected a Java boolean value.',
    )
    expect(tc.getOutputValidationError(makeCase([], '[1, "x"]'), 'list[int]')).toBe(
      'Expected a Java int[] value.',
    )
  })

  it('loads Java and C booleans and null as the languages write them', () => {
    for (const language of ['java', 'c']) {
      const { tc } = setup(language)
      tc.loadFromBackend([makeCase([true, [false, true], 'True', null], false)])
      const [loaded] = tc.testCases.value
      expect(loaded.inputs).toEqual(['true', '[false,true]', '"True"', 'null'])
      expect(loaded.expected_output).toBe('false')
    }
  })

  it('round-trips a Java boolean through load and save', () => {
    const { tc } = setup('java')
    tc.loadFromBackend([makeCase([[1, 2]], true)])
    const [saved] = tc.convertForBackend([param('list[int]')], 'bool')
    expect(saved.expected_output).toBe(true)
    expect(saved.inputs).toEqual([[1, 2]])
  })

  it.each(['java', 'c'])('takes %s array literals', (language) => {
    const { tc } = setup(language)
    const testCase = makeCase(['{1, 2, 3}', '{"a", "b"}', '{1, 2}'], '{true, false}')
    const params = [param('list[int]'), param('list[str]'), param('str')]
    params.forEach((_, i) => {
      expect(tc.getParameterValidationError(testCase, i, params)).toBeNull()
    })
    expect(tc.getOutputValidationError(testCase, 'list[bool]')).toBeNull()

    tc.setTestCases([testCase])
    const [saved] = tc.convertForBackend(params, 'list[bool]')
    // Text typed for a string stays text
    expect(saved.inputs).toEqual([[1, 2, 3], ['a', 'b'], '{1, 2}'])
    expect(saved.expected_output).toEqual([true, false])
  })

  it('checks the items of an array literal', () => {
    const { tc } = setup('java')
    expect(tc.getParameterValidationError(makeCase(['{1, "x"}'], ''), 0, [param('list[int]')])).toBe(
      'Expected a Java int[] value.',
    )
    expect(tc.getOutputValidationError(makeCase([], '{3000000000}'), 'list[int]')).toBe(
      '3000000000 does not fit a Java int (-2147483648 to 2147483647).',
    )
  })

  it('does not take array literals in Python', () => {
    const { tc } = setup(null)
    const testCase = makeCase(['{1, 2}'], '')
    expect(tc.getParameterValidationError(testCase, 0, [param('list[int]')])).not.toBeNull()
  })

  it('keeps Python booleans and None capitalized', () => {
    const { tc } = setup(null)
    tc.loadFromBackend([makeCase([true, null], false)])
    const [loaded] = tc.testCases.value
    expect(loaded.inputs).toEqual(['True', 'None'])
    expect(loaded.expected_output).toBe('False')
  })

  it('shows the detected-type badge for Python only', () => {
    expect(setup(null).tc.showsDetectedType()).toBe(true)
    expect(setup('python').tc.showsDetectedType()).toBe(true)
    expect(setup('java').tc.showsDetectedType()).toBe(false)
    expect(setup('c').tc.showsDetectedType()).toBe(false)
  })

  it('places server messages next to the test case they name', () => {
    const { tc } = setup('java')
    tc.setTestCases([makeCase(['1'], '1'), makeCase(['2'], '2')])
    const unmatched = tc.setServerErrors([
      'Test 2, parameter p: 3000000000 does not fit in a Java int',
      'Something general',
    ])
    expect(unmatched).toEqual(['Something general'])
    expect(tc.getServerErrors(0)).toEqual([])
    expect(tc.getServerErrors(1)).toEqual([
      'Test 2, parameter p: 3000000000 does not fit in a Java int',
    ])

    // Editing that test case clears its messages
    tc.updateParameterValue(tc.testCases.value[1], 0, '3')
    expect(tc.getServerErrors(1)).toEqual([])
  })

  it('drops server messages when a test case is removed', () => {
    const { tc } = setup('c')
    tc.setTestCases([makeCase(['1'], '1'), makeCase(['2'], '2')])
    tc.setServerErrors(['Test 2, expected output: expected an int'])
    tc.removeTestCase(0)
    expect(tc.getServerErrors(0)).toEqual([])
    expect(tc.getServerErrors(1)).toEqual([])
  })
})
