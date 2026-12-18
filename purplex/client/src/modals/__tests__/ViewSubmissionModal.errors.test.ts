import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import ViewSubmissionModal from '../ViewSubmissionModal.vue'
import { testResultError } from '@/utils/testValueFormatter'

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(), resolve: vi.fn(() => ({ href: '' })) }),
}))

beforeEach(() => {
  // The resizable columns read their widths from localStorage.
  vi.stubGlobal('localStorage', {
    getItem: vi.fn(() => null),
    setItem: vi.fn(),
    removeItem: vi.fn(),
    clear: vi.fn(),
    length: 0,
    key: vi.fn(() => null),
  })
})

const COMPILE_ERROR = "Compilation failed:\nSolution.java:7: error: ';' expected\n    return true"

const stubs = {
  Teleport: true,
  Editor: { template: '<div />' },
  // The generic code and test layout is this component's slot.
  SubmissionDetailContent: { template: '<div><slot /></div>' },
}

function mountWith(testResults: Array<Record<string, unknown>>) {
  return mount(ViewSubmissionModal, {
    props: {
      isVisible: true,
      submission: {
        id: '1',
        submission_type: 'debug_fix',
        programming_language: 'java',
        processed_code: 'public static boolean isSorted(int[] nums) { return true }',
        test_results: testResults,
      } as never,
    },
    global: { stubs },
  })
}

describe('ViewSubmissionModal: failing tests', () => {
  it('shows the compile error instead of an empty value', () => {
    // Submission details send a test's error as error_message only.
    const wrapper = mountWith([
      {
        passed: false,
        expected: true,
        actual: '',
        error_message: COMPILE_ERROR,
        inputs: [[1, 2, 3]],
      },
    ])
    const actual = wrapper.find('.test-item.failing code.actual')
    expect(actual.exists()).toBe(true)
    expect(actual.text()).toContain("Solution.java:7: error: ';' expected")
    expect(actual.classes()).toContain('is-error')
  })

  it('still shows the value of a test that failed without an error', () => {
    const wrapper = mountWith([{ passed: false, expected: 6, actual: 5, error_message: '' }])
    const actual = wrapper.find('.test-item.failing code.actual')
    expect(actual.text()).toBe('5')
    expect(actual.classes()).not.toContain('is-error')
  })
})

describe('testResultError', () => {
  it('reads error, then error_message, and ignores blanks', () => {
    expect(testResultError({ error: 'boom', error_message: 'other' })).toBe('boom')
    expect(testResultError({ error: null, error_message: 'other' })).toBe('other')
    expect(testResultError({ error: '  ', error_message: '' })).toBeNull()
    expect(testResultError({})).toBeNull()
  })
})
