import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import axios from 'axios'
import ProbeableFeedback from '../ProbeableFeedback.vue'
import RefuteFeedback from '../RefuteFeedback.vue'
import ProbeableCodeDetail from '../../../../modals/submission-detail/types/ProbeableCodeDetail.vue'
import ProbeableSpecDetail from '../../../../modals/submission-detail/types/ProbeableSpecDetail.vue'
import RefuteDetail from '../../../../modals/submission-detail/types/RefuteDetail.vue'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../../../composables/useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../../../test/languageMetadata'

vi.mock('axios', () => ({ default: { get: vi.fn() } }))

const stubs = { Editor: true }

beforeEach(async () => {
  resetProgrammingLanguagesCache()
  vi.mocked(axios.get).mockResolvedValue({ data: LANGUAGE_METADATA })
  await loadProgrammingLanguages()
})
afterEach(resetProgrammingLanguagesCache)

describe('ProbeableFeedback by language', () => {
  const mountFeedback = (programmingLanguage: string | undefined, problemType = 'probeable_code') =>
    mount(ProbeableFeedback, {
      props: {
        problemType,
        programmingLanguage,
        codeResults: ['code'],
        testResults: [{
          success: false, testsPassed: 0, totalTests: 1,
          test_results: [{ function_call: 'f({1})', expected_output: [true], actual_output: [false], isSuccessful: false }],
        }],
      },
      global: { stubs },
    })

  it.each(['java', 'c'])('writes values and highlights code in %s, without Python Tutor', (language) => {
    const wrapper = mountFeedback(language)
    expect(wrapper.text()).toContain('{true}')
    expect(wrapper.text()).toContain('{false}')
    expect(wrapper.findComponent({ name: 'Editor' }).props('language')).toBe(language)
    expect(wrapper.find('.debug-btn').exists()).toBe(false)
  })

  it('writes Python values as Python literals', () => {
    const wrapper = mountFeedback(undefined)
    expect(wrapper.text()).toContain('[True]')
    expect(wrapper.text()).toContain('[False]')
    expect(wrapper.find('.debug-btn').exists()).toBe(true)
  })
})

describe('RefuteFeedback by language', () => {
  const mountFeedback = (programmingLanguage: string | undefined, result: Record<string, unknown> = {}) =>
    mount(RefuteFeedback, {
      props: {
        programmingLanguage,
        refuteResult: {
          claim_disproven: true,
          execution_success: true,
          // Keys out of order: the call follows the signature
          input_args: { on: true, xs: [1, 2] },
          result_value: ['é'],
          function_signature: 'def f(xs: list[int], on: bool) -> list[str]:',
          ...result,
        },
      },
    })

  it.each(['java', 'c'])('shows the call and the result in %s', (language) => {
    const wrapper = mountFeedback(language)
    expect(wrapper.find('.input-display').text()).toBe('f({1, 2}, true)')
    expect(wrapper.find('.output-display code').text()).toBe('{"é"}')
    expect(wrapper.attributes('programming-language')).toBeUndefined()
  })

  it('shows the call without a signature', () => {
    expect(mountFeedback('java', { function_signature: undefined }).find('.input-display').text()).toBe('f(true, {1, 2})')
  })

  it.each([[null, 'None'], [true, 'True'], [[false], '[False]'], ['é', '"é"']])(
    'writes Python values as Python literals (%j)',
    (result_value, shown) => {
      const wrapper = mountFeedback(undefined, { result_value })
      expect(wrapper.find('.input-display').text()).toBe('{\n  "on": True,\n  "xs": [1,2]\n}')
      expect(wrapper.find('.output-display code').text()).toBe(shown)
    },
  )
})

describe('submission details by language', () => {
  const signature = 'def f(xs: list[int]) -> bool:'

  it.each([
    ['java', 'public static boolean f(int[] xs)'],
    ['c', 'bool f(const int* xs, int xs_len)'],
    ['python', signature],
    [undefined, signature],
  ])('shows the signature for %s', (programming_language, expected) => {
    for (const component of [ProbeableCodeDetail, ProbeableSpecDetail, RefuteDetail]) {
      const wrapper = mount(component as typeof RefuteDetail, {
        props: {
          typeData: { function_signature: signature, claim_text: 'c', function_name: 'f' },
          submission: { raw_input: '{"xs": [1]}', programming_language },
        },
        global: { stubs },
      })
      expect(wrapper.find('.signature-box').text()).toBe(expected)
    }
  })

  it('shows the counterexample as a call in Java, as sent in Python', () => {
    const text = (programming_language: string, raw_input: string) =>
      mount(RefuteDetail, {
        props: {
          typeData: { function_signature: signature, claim_text: 'c', function_name: 'f' },
          submission: { raw_input, programming_language },
        },
      }).find('.input-box').text()
    expect(text('java', '{"xs": [1, 2]}')).toBe('f({1, 2})')
    expect(text('java', 'not json')).toBe('not json')
    expect(text('python', '{"xs": [1, 2]}')).toBe('{"xs": [1, 2]}')
  })

  it('highlights the submitted code in its language', () => {
    const wrapper = mount(ProbeableCodeDetail, {
      props: { typeData: { function_signature: signature }, submission: { programming_language: 'c' } },
      global: { stubs },
    })
    const editor = wrapper.findComponent({ name: 'Editor' })
    expect(editor.props('language')).toBe('c')
    expect(editor.props('value')).toBe('// No code available')
  })
})
