import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import axios from 'axios'
import DebugFixFeedback from '../DebugFixFeedback.vue'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../../../composables/useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../../../test/languageMetadata'

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}))

const COMPILE_ERROR = [
  'Line 3: error: incompatible types: String cannot be converted to int',
  '        return "x";',
  '               ^',
].join('\n')

function mountFeedback(programmingLanguage: string | undefined, rows: Array<Record<string, unknown>>) {
  return mount(DebugFixFeedback, {
    props: {
      codeResults: ['code'],
      testResults: [{ test_results: rows }] as never,
      ...(programmingLanguage ? { programmingLanguage } : {}),
    },
    global: { stubs: { Editor: true, PyTutorModal: true } },
  })
}

describe('DebugFixFeedback by language', () => {
  beforeEach(async () => {
    resetProgrammingLanguagesCache()
    vi.mocked(axios.get).mockResolvedValue({ data: LANGUAGE_METADATA })
    await loadProgrammingLanguages()
  })

  afterEach(() => {
    resetProgrammingLanguagesCache()
  })

  it('writes Java values as Java literals', () => {
    const wrapper = mountFeedback('java', [{
      isSuccessful: false,
      function_call: 'f({1, 2}, "a")',
      expected_output: [true, false],
      actual_output: null,
    }])

    expect(wrapper.find('.test-call').text()).toBe('f({1, 2}, "a")')
    expect(wrapper.find('.expected').text()).toBe('{true, false}')
    expect(wrapper.find('.actual').text()).toBe('null')
  })

  it('writes Python values as Python literals', () => {
    const wrapper = mountFeedback(undefined, [{
      isSuccessful: false,
      function_call: 'f([1, 2], "a")',
      expected_output: [true, false],
      actual_output: null,
    }])

    expect(wrapper.find('.expected').text()).toBe('[True,False]')
    expect(wrapper.find('.actual').text()).toBe('None')
  })

  it('shows a multi-line compile error unchanged in the error style', () => {
    const wrapper = mountFeedback('java', [
      { isSuccessful: false, function_call: 'f(1)', expected_output: 1, actual_output: null, error: COMPILE_ERROR },
    ])

    const actual = wrapper.find('.actual')
    expect(actual.classes()).toContain('is-error')
    // textContent, not text(): newlines and indentation must survive.
    expect(actual.element.textContent).toBe(COMPILE_ERROR)
  })

  it('offers the Python Tutor debugger only for languages it can trace', () => {
    const row = { isSuccessful: false, function_call: 'f(1)', expected_output: 1, actual_output: 2 }
    expect(mountFeedback('python', [row]).find('.debug-btn').exists()).toBe(true)
    expect(mountFeedback(undefined, [row]).find('.debug-btn').exists()).toBe(true)
    expect(mountFeedback('java', [row]).find('.debug-btn').exists()).toBe(false)
    expect(mountFeedback('c', [row]).find('.debug-btn').exists()).toBe(false)
  })
})
