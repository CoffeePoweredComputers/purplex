import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import DOMPurify from 'dompurify'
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

/** Opens a hint when clicked, like HintButton inside the real panel. */
const CodePanelStub = {
  name: 'EmbedCodePanel',
  props: { problem: { type: Object, required: true }, attempts: { type: Number, default: 0 } },
  emits: ['hint-used'],
  render(this: { attempts: number; $emit: (event: string, ...args: unknown[]) => void }) {
    return h('button', {
      class: 'code-panel-stub',
      'data-attempts': String(this.attempts),
      onClick: () => this.$emit('hint-used', 'variable_fade'),
    })
  },
}

const PROBLEM = {
  slug: 'explain-me',
  title: 'Explain me',
  problem_type: 'eipl',
  reference_solution: 'def f(a, b):\n    return a + b',
  feedback_config: {},
}

function mountProblem(problem: object = PROBLEM, feedbackStub: object = FeedbackStub) {
  const bridge = { reportScore: vi.fn(), sendEvent: vi.fn() }
  const wrapper = mount(EmbedProblem, {
    props: { problem: problem as never, bridge },
    global: {
      stubs: {
        EmbedCodePanel: CodePanelStub,
        TerminalDisplay: true,
        FunctionCallTable: true,
        InputSelector: InputStub,
        FeedbackSelector: feedbackStub,
      },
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

  it('shows the code with its hints for EiPL, and sends the hints opened with the next answer', async () => {
    const post = vi.spyOn(axios, 'post').mockResolvedValue({ data: { status: 'processing', task_id: 't1' } })
    connectToSubmission.mockImplementation((_id: string, onSuccess: (r: unknown) => void) => {
      onSuccess({ score: 0, user_input: 'x', result: { variations: [], test_results: [] } })
      return Promise.resolve(() => {})
    })
    const { wrapper } = mountProblem()
    expect(wrapper.find('.code-panel-stub').attributes('data-attempts')).toBe('0')

    await wrapper.find('.code-panel-stub').trigger('click')
    await wrapper.find('.submit-stub').trigger('click')
    await flushPromises()
    expect(post).toHaveBeenLastCalledWith('/api/submit/', {
      problem_slug: 'explain-me',
      raw_input: 'adds two numbers',
      activated_hints: [{ hint_type: 'variable_fade', trigger_type: 'manual' }],
    })
    // The graded attempt counts (it may unlock hints); the hints were for that one.
    expect(wrapper.find('.code-panel-stub').attributes('data-attempts')).toBe('1')

    await wrapper.find('.submit-stub').trigger('click')
    await flushPromises()
    expect(post).toHaveBeenLastCalledWith('/api/submit/', {
      problem_slug: 'explain-me',
      raw_input: 'adds two numbers',
    })
  })

  it.each([
    ['an image (Prompt)', { problem_type: 'prompt', display_config: { show_reference_code: false, show_image: true, image_url: 'https://x/i.png', image_alt_text: 'A chart' } }, 'img[alt="A chart"]'],
    ['a terminal run (Prompt)', { problem_type: 'prompt', display_config: { show_reference_code: false, show_terminal: true, display_data: { runs: [] } } }, 'terminal-display-stub'],
    ['a function table (Prompt)', { problem_type: 'prompt', display_config: { show_reference_code: false, show_function_table: true, display_data: { calls: [] } } }, 'function-call-table-stub'],
  ])('shows %s instead of code', (_label, fields, selector) => {
    const { wrapper } = mountProblem({ ...PROBLEM, reference_solution: null, ...fields })
    expect(wrapper.find(selector).exists()).toBe(true)
    expect(wrapper.find('.code-panel-stub').exists()).toBe(false)
  })

  it.each(['debug_fix', 'probeable_code', 'probeable_spec'])(
    'shows the description, never code, for %s',
    (problemType) => {
      const { wrapper } = mountProblem({
        ...PROBLEM,
        problem_type: problemType,
        reference_solution: null,
        description: 'Fix **the** bug.',
        display_config: { show_reference_code: false },
      })
      expect(wrapper.find('.problem-description strong').text()).toBe('the')
      expect(wrapper.find('.code-panel-stub').exists()).toBe(false)
    }
  )

  it('renders the description only through DOMPurify', () => {
    // happy-dom's parser does not let DOMPurify behave as in a browser, so
    // this checks the wiring; the sanitiser itself is DOMPurify's job.
    const sanitize = vi.spyOn(DOMPurify, 'sanitize').mockReturnValue('<p class="clean">ok</p>')
    const description = 'Hello <img src="x" onerror="parent.postMessage(1, \'*\')"> **world**'
    const { wrapper } = mountProblem({
      ...PROBLEM,
      problem_type: 'debug_fix',
      reference_solution: null,
      description,
      display_config: { show_reference_code: false },
    })
    expect(sanitize).toHaveBeenCalledTimes(1)
    expect(String(sanitize.mock.calls[0][0])).toContain('<strong>world</strong>')
    expect(wrapper.find('.problem-description .clean').text()).toBe('ok')
    expect(wrapper.find('.problem-description').html()).not.toContain('onerror')
    sanitize.mockRestore()
  })

  it('shows only the input for MCQ (its question is in the input)', () => {
    const { wrapper } = mountProblem({
      ...PROBLEM,
      problem_type: 'mcq',
      reference_solution: null,
      description: 'Pick one',
      display_config: { show_reference_code: false },
    })
    expect(wrapper.findAll('section')).toHaveLength(1)
    expect(wrapper.find('.submit-stub').exists()).toBe(true)
  })

  it('shows a synchronous Refute result in the Refute feedback', async () => {
    vi.spyOn(axios, 'post').mockResolvedValue({
      data: {
        status: 'complete',
        score: 100,
        is_correct: true,
        input_args: { x: -5 },
        result_value: -10,
        claim_disproven: true,
        execution_success: true,
        claim_text: 'Always positive',
      },
    })
    // FeedbackSelector forwards refute-result to RefuteFeedback (its root).
    const RefuteStub = {
      name: 'FeedbackSelector',
      inheritAttrs: false,
      render(this: { $attrs: { refuteResult?: { claim_disproven: boolean } } }) {
        return h('div', { class: 'refute-stub' }, String(this.$attrs.refuteResult?.claim_disproven))
      },
    }
    const { wrapper, bridge } = mountProblem(
      { ...PROBLEM, problem_type: 'refute', display_config: { show_reference_code: true } },
      RefuteStub
    )
    await wrapper.find('.submit-stub').trigger('click')
    await flushPromises()
    expect(wrapper.find('.refute-stub').text()).toBe('true')
    expect(connectToSubmission).not.toHaveBeenCalled()
    expect(bridge.reportScore).toHaveBeenCalledWith(100, 100, expect.any(Object))
  })
})
