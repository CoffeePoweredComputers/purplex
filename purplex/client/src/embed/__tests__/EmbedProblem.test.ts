import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { h } from 'vue'
import { testI18n } from '@/test/setup'
import embedMessages from '@/i18n/locales/en/embed.json'
import EmbedProblem from '../EmbedProblem.vue'

const { connectToSubmission } = vi.hoisted(() => ({ connectToSubmission: vi.fn() }))
vi.mock('@/services/sseService', () => ({ sseService: { connectToSubmission } }))

testI18n.global.mergeLocaleMessage('en', embedMessages)

/** Emits submit with its v-model value, like the real input components. */
const InputStub = {
  name: 'InputSelector',
  props: { modelValue: { type: String, default: '' } },
  emits: ['update:modelValue', 'submit'],
  render(this: { $emit: (event: string, ...args: unknown[]) => void }) {
    return h('button', {
      class: 'submit-stub',
      onClick: () => {
        this.$emit('update:modelValue', '  adds two numbers  ')
        this.$emit('submit')
      },
    })
  },
}

const FeedbackStub = {
  name: 'FeedbackSelector',
  props: {
    isLoading: { type: Boolean, default: false },
    codeResults: { type: Array, default: () => [] },
    progress: { type: Number, default: 0 },
  },
  render(this: { isLoading: boolean; codeResults: unknown[]; progress: number }) {
    return h('div', { class: 'feedback-stub' }, `${this.isLoading} ${this.codeResults.length} ${this.progress}`)
  },
}

const PROBLEM = {
  slug: 'explain-me',
  title: 'Explain me',
  problem_type: 'eipl',
  reference_solution: 'def f(a, b):\n    return a + b',
  feedback_config: {},
}

function mountProblem() {
  const bridge = { reportScore: vi.fn(), sendEvent: vi.fn() }
  const wrapper = mount(EmbedProblem, {
    props: { problem: PROBLEM as never, bridge },
    global: {
      stubs: { Editor: true, InputSelector: InputStub, FeedbackSelector: FeedbackStub },
    },
  })
  return { wrapper, bridge }
}

function refusal(status: number, code?: string) {
  return Object.assign(new Error('refused'), { response: { status, data: { code } } })
}

afterEach(() => {
  vi.restoreAllMocks()
  connectToSubmission.mockReset()
})

describe('EmbedProblem', () => {
  it('submits, shows the feedback component while grading and with the result', async () => {
    const post = vi.spyOn(axios, 'post').mockResolvedValue({ data: { status: 'processing', task_id: 't1' } })
    let deliver: (result: unknown) => void = () => {}
    connectToSubmission.mockImplementation((_id: string, onSuccess: (r: unknown) => void) => {
      deliver = onSuccess
      return Promise.resolve(() => {})
    })
    const { wrapper, bridge } = mountProblem()
    expect(wrapper.find('.feedback-stub').exists()).toBe(false)

    await wrapper.find('.submit-stub').trigger('click')
    await flushPromises()
    expect(post).toHaveBeenCalledWith('/api/submit/', { problem_slug: 'explain-me', raw_input: 'adds two numbers' })
    expect(wrapper.find('.feedback-stub').text()).toBe('true 0 0')

    deliver({
      submission_id: 's1',
      score: 100,
      is_correct: true,
      completion_status: 'complete',
      user_input: 'adds two numbers',
      result: { variations: [{ code: 'a' }], test_results: [{ success: true }] },
    })
    await flushPromises()
    expect(wrapper.find('.feedback-stub').text()).toBe('false 1 1')
    expect(bridge.reportScore).toHaveBeenCalledWith(100, 100, expect.any(Object))
  })

  it('shows "Demo limit reached for today." when the submission hits a cap', async () => {
    vi.spyOn(axios, 'post').mockRejectedValue(refusal(429, 'demo_limit_reached'))
    const { wrapper } = mountProblem()
    await wrapper.find('.submit-stub').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toBe('Demo limit reached for today.')
    expect(connectToSubmission).not.toHaveBeenCalled()
  })

  it('asks to try again later when the demo queue is backed up', async () => {
    vi.spyOn(axios, 'post').mockRejectedValue(refusal(503, 'demo_unavailable'))
    const { wrapper } = mountProblem()
    await wrapper.find('.submit-stub').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toBe('The demo is busy right now. Please try again later.')
  })

  it('says when grading timed out', async () => {
    vi.spyOn(axios, 'post').mockResolvedValue({ data: { status: 'processing', task_id: 't1' } })
    connectToSubmission.mockImplementation((_id: string, _ok: unknown, options: { onTimeout: () => void }) => {
      options.onTimeout()
      return Promise.resolve(() => {})
    })
    const { wrapper } = mountProblem()
    await wrapper.find('.submit-stub').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toBe('Grading is taking too long. Please try again later.')
  })
})
