import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import SubmissionDetailPage from '../SubmissionDetailPage.vue'

const COMPILE_ERROR = "Compilation failed:\nsolution.c:3: error: expected ';' before '}' token"

const getSubmission = vi.fn()

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { submissionId: '7', courseId: 'CS101-2024' } }),
}))

vi.mock('@/composables/useContentContext', () => ({
  provideContentContext: () => ({
    isAdmin: ref(false),
    api: ref({ getSubmission }),
  }),
}))

const stubs = {
  ContentEditorLayout: { template: '<div><slot /></div>' },
  Editor: { template: '<div />' },
  // The generic code and test layout is this component's slot.
  SubmissionDetailContent: { template: '<div><slot /></div>' },
}

async function mountWith(testResults: Array<Record<string, unknown>>) {
  getSubmission.mockResolvedValue({
    id: 7,
    submission_type: 'debug_fix',
    programming_language: 'c',
    processed_code: 'int sum(const int* nums, int nums_len) { return 0 }',
    test_results: testResults,
  })
  const wrapper = mount(SubmissionDetailPage, { global: { stubs } })
  await flushPromises()
  return wrapper
}

describe('SubmissionDetailPage: failing tests', () => {
  it('shows the compile error instead of an empty value', async () => {
    // Submission details send a test's error as error_message only.
    const wrapper = await mountWith([
      { passed: false, expected: 6, actual: '', error_message: COMPILE_ERROR },
    ])
    const actual = wrapper.find('.test-item.failing .test-actual')
    expect(actual.exists()).toBe(true)
    expect(actual.text()).toContain("solution.c:3: error: expected ';'")
    expect(actual.classes()).toContain('is-error')
  })

  it('still shows the value of a test that failed without an error', async () => {
    const wrapper = await mountWith([{ passed: false, expected: 6, actual: 5, error_message: '' }])
    const actual = wrapper.find('.test-item.failing .test-actual')
    expect(actual.text()).toContain('5')
    expect(actual.classes()).not.toContain('is-error')
  })
})
