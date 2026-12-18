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

function mountWith(
  testResults: Array<Record<string, unknown>>,
  language = 'java',
  problem: Record<string, unknown> = { title: 'Fix isSorted', function_name: 'isSorted' },
) {
  return mount(ViewSubmissionModal, {
    props: {
      isVisible: true,
      submission: {
        id: '1',
        submission_type: 'debug_fix',
        programming_language: language,
        problem,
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

describe('ViewSubmissionModal: test calls', () => {
  // Seeded and imported tests can carry a Python-style description.
  const failing = (inputs: unknown, description = '') => ({
    passed: false, expected: true, actual: false, error_message: '', inputs, description,
  })

  it('writes a Java call the way the student feedback does', () => {
    const wrapper = mountWith([failing([[1, 1, 2]], 'isSorted[[1, 1, 2]]')])
    expect(wrapper.find('.test-item.failing .test-call').text()).toBe('isSorted({1, 1, 2})')
  })

  it('writes a C call with C literals', () => {
    const wrapper = mountWith(
      [failing([[5], 'a', true])],
      'c',
      { title: 'Fix sumArray', function_name: 'sumArray' },
    )
    expect(wrapper.find('.test-item.failing .test-call').text()).toBe('sumArray({5}, "a", true)')
  })

  it('leaves Python as it was', () => {
    const problem = { title: 'Sum', function_name: 'sum_list' }
    const described = mountWith([failing([[1, 2]], 'sum_list([1, 2]) = 3')], 'python', problem)
    expect(described.find('.test-item.failing .test-call').text()).toBe('sum_list([1, 2])')
    const bare = mountWith([failing([5])], 'python', problem)
    expect(bare.find('.test-item.failing .test-call').text()).toBe('test([5])')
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
