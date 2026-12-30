import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import DOMPurify from 'dompurify'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { h, nextTick, ref, type Ref } from 'vue'
import { testI18n } from '@/test/setup'
import embedMessages from '@/i18n/locales/en/embed.json'
import { starterCode } from '../../components/activities/inputs/shared/starterCode'
import { loadProgrammingLanguages, resetProgrammingLanguagesCache } from '../../composables/useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../test/languageMetadata'
import EmbedProblem from '../EmbedProblem.vue'
import { NARROW_FRAME_QUERY } from '../embedLayout'

const { connectToSubmission } = vi.hoisted(() => ({ connectToSubmission: vi.fn() }))
vi.mock('@/services/sseService', () => ({ sseService: { connectToSubmission } }))

testI18n.global.mergeLocaleMessage('en', embedMessages)

/** Emits submit with its v-model value, like the real input components. */
const InputStub = {
  name: 'InputSelector',
  props: { modelValue: { type: String, default: '' } },
  emits: ['update:modelValue', 'submit'],
  render(this: { modelValue: string; $emit: (event: string, ...args: unknown[]) => void }) {
    return h('button', {
      class: 'submit-stub',
      'data-value': this.modelValue,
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
    referenceCode: { type: String, default: '' },
  },
  render(this: { isLoading: boolean; codeResults: unknown[]; progress: number; referenceCode: string }) {
    return h('div', { class: 'feedback-stub', 'data-reference': this.referenceCode }, `${this.isLoading} ${this.codeResults.length} ${this.progress}`)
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

function mountProblem(
  problem: object = PROBLEM,
  feedbackStub: object = FeedbackStub,
  hostState: Ref<unknown> = ref(null)
) {
  const bridge = { reportScore: vi.fn(), sendEvent: vi.fn(), growFrame: vi.fn(), hostState }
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
    // The results pane is there before the first submission, empty.
    expect(wrapper.find('.feedback-stub').exists()).toBe(false)
    expect(wrapper.find('.embed-pane--results').text()).toContain('Results appear here.')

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
    expect(wrapper.find('.embed-results-empty').exists()).toBe(false)
    expect(bridge.reportScore).toHaveBeenCalledWith(100, 100, expect.any(Object))
  })

  it.each([
    ['the code of the segment analysis', 'def g(x):\n    return x'],
    ['no code when the result withholds it', null],
  ])('passes %s to the feedback, not the problem payload', async (_label, reference_code) => {
    vi.spyOn(axios, 'post').mockResolvedValue({ data: { status: 'processing', task_id: 't1' } })
    let deliver: (result: unknown) => void = () => {}
    connectToSubmission.mockImplementation((_id: string, onSuccess: (r: unknown) => void) => {
      deliver = onSuccess
      return Promise.resolve(() => {})
    })
    const { wrapper } = mountProblem({
      ...PROBLEM,
      problem_type: 'probeable_spec',
      feedback_config: { show_segmentation: true },
    })
    await wrapper.find('.submit-stub').trigger('click')
    await flushPromises()
    deliver({
      submission_id: 's1',
      score: 100,
      is_correct: true,
      completion_status: 'complete',
      result: { student_code: 'x', test_results: [], segmentation: { segment_count: 1, reference_code } },
    })
    await flushPromises()
    expect(wrapper.find('.feedback-stub').attributes('data-reference')).toBe(reference_code ?? '')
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
    expect(wrapper.findAll('.embed-pane--work section')).toHaveLength(1)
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

  it('says above the results whether the course site has the grade (LTI)', async () => {
    vi.spyOn(axios, 'post').mockResolvedValue({
      data: { status: 'complete', submission_id: 's1', score: 100, completion_status: 'complete' },
    })
    const ltiGrade = vi
      .fn()
      .mockResolvedValueOnce({ state: 'none', score: null })
      .mockResolvedValue({ state: 'sent', score: 100 })
    const { wrapper } = mountProblem({ ...PROBLEM, problem_type: 'mcq' })
    expect(wrapper.find('.embed-grade').exists()).toBe(false)
    await wrapper.setProps({ ltiGrade })
    await flushPromises()
    expect(ltiGrade).toHaveBeenCalledTimes(1)
    await wrapper.find('.submit-stub').trigger('click')
    await flushPromises()
    expect(ltiGrade).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.embed-pane--results > :first-child').text()).toBe(
      'Your course site has your best score so far: 100%.'
    )
  })

  it('puts the problem and the input on the left, the results on the right, without tabs', () => {
    const { wrapper } = mountProblem()
    const work = wrapper.find('.embed-pane--work')
    expect(work.find('.code-panel-stub').exists()).toBe(true)
    expect(work.find('.submit-stub').exists()).toBe(true)
    expect(wrapper.find('.embed-pane--results').exists()).toBe(true)
    expect(wrapper.find('[role="tablist"]').exists()).toBe(false)
    expect(work.attributes('role')).toBeUndefined()
  })

  it.each([
    ['eipl', { showNextProblem: false }],
    ['prompt', { showNextProblem: false }],
    ['debug_fix', { showSubmittedCode: false }],
    ['probeable_code', { showSubmittedCode: false }],
    ['probeable_spec', {}],
    ['mcq', {}],
    ['refute', {}],
  ])('passes the embed trims of %s to the feedback component', async (problemType, expected) => {
    vi.spyOn(axios, 'post').mockReturnValue(new Promise(() => {}))
    const AttrsStub = {
      name: 'FeedbackSelector',
      inheritAttrs: false,
      render(this: { $attrs: Record<string, unknown> }) {
        const { showNextProblem, showSubmittedCode } = this.$attrs
        return h('div', { class: 'attrs-stub' }, JSON.stringify({ showNextProblem, showSubmittedCode }))
      },
    }
    const { wrapper } = mountProblem({ ...PROBLEM, problem_type: problemType }, AttrsStub)
    await wrapper.find('.submit-stub').trigger('click')
    expect(JSON.parse(wrapper.find('.attrs-stub').text())).toEqual(expected)
  })

  describe('in a narrow frame', () => {
    /** v-show state (happy-dom does no layout). */
    const shown = (w: ReturnType<typeof mountProblem>['wrapper'], selector: string) =>
      (w.find(selector).element as HTMLElement).style.display !== 'none'
    let listeners: Array<() => void>

    beforeEach(() => {
      listeners = []
      vi.spyOn(window, 'matchMedia').mockImplementation(
        (query: string) =>
          ({
            matches: query === NARROW_FRAME_QUERY,
            media: query,
            addEventListener: (_type: string, fn: () => void) => listeners.push(fn),
            removeEventListener: vi.fn(),
          }) as unknown as MediaQueryList
      )
    })

    it('shows two tabs, Problem first', async () => {
      const { wrapper } = mountProblem()
      await flushPromises()
      const tabs = wrapper.findAll('[role="tab"]')
      expect(tabs.map((t) => t.text())).toEqual(['Problem', 'Results'])
      expect(tabs[0].attributes('aria-selected')).toBe('true')
      expect(wrapper.find('#embed-pane-problem').attributes('role')).toBe('tabpanel')
      expect(shown(wrapper, '#embed-pane-problem')).toBe(true)
      expect(shown(wrapper, '#embed-pane-results')).toBe(false)

      await tabs[0].trigger('keydown', { key: 'ArrowRight' })
      expect(shown(wrapper, '#embed-pane-results')).toBe(true)
      expect(shown(wrapper, '#embed-pane-problem')).toBe(false)
    })

    it('opens the Results tab when grading finishes, not before', async () => {
      vi.spyOn(axios, 'post').mockResolvedValue({ data: { status: 'processing', task_id: 't1' } })
      let deliver: (result: unknown) => void = () => {}
      connectToSubmission.mockImplementation((_id: string, onSuccess: (r: unknown) => void) => {
        deliver = onSuccess
        return Promise.resolve(() => {})
      })
      const { wrapper } = mountProblem()
      await flushPromises()

      await wrapper.find('.submit-stub').trigger('click')
      await flushPromises()
      expect(shown(wrapper, '#embed-pane-problem')).toBe(true)

      deliver({ score: 50, user_input: 'x', result: { variations: [{ code: 'a' }], test_results: [] } })
      await flushPromises()
      expect(shown(wrapper, '#embed-pane-results')).toBe(true)
      expect(shown(wrapper, '#embed-pane-problem')).toBe(false)
      expect(wrapper.find('#embed-tab-results').attributes('aria-selected')).toBe('true')
    })
  })

  describe('answer kept by a SPLICE host (SPLICE.getState.response)', () => {
    const stored = (answer: string, extra: object = {}) => ({
      v: 1,
      problem: 'explain-me',
      problem_type: 'eipl',
      is_correct: false,
      completion_status: 'partial',
      answer,
      ...extra,
    })
    const value = (wrapper: ReturnType<typeof mountProblem>['wrapper']) =>
      wrapper.find('.submit-stub').attributes('data-value')

    it('puts the stored answer back when the state is there at mount', () => {
      const { wrapper } = mountProblem(PROBLEM, FeedbackStub, ref(stored('adds a and b')))
      expect(value(wrapper)).toBe('adds a and b')
    })

    it('puts it back when the reply arrives after the problem rendered', async () => {
      const hostState = ref<unknown>(null)
      const { wrapper } = mountProblem(PROBLEM, FeedbackStub, hostState)
      expect(value(wrapper)).toBe('')
      hostState.value = JSON.stringify(stored('late answer'))
      await nextTick()
      expect(value(wrapper)).toBe('late answer')
    })

    it('replaces the untouched starting code of a Debug-fix problem', async () => {
      const hostState = ref<unknown>(null)
      const debugFix = { ...PROBLEM, problem_type: 'debug_fix', input_config: { initial_code: 'buggy' } }
      const { wrapper } = mountProblem(debugFix, FeedbackStub, hostState)
      await wrapper.findComponent({ name: 'InputSelector' }).vm.$emit('update:modelValue', 'buggy')
      hostState.value = stored('fixed', { problem_type: 'debug_fix' })
      await nextTick()
      expect(value(wrapper)).toBe('fixed')
    })

    it('replaces the untouched starter function of a Java Probeable Code problem', async () => {
      resetProgrammingLanguagesCache()
      const get = vi.spyOn(axios, 'get').mockResolvedValue({ data: LANGUAGE_METADATA })
      await loadProgrammingLanguages()
      const problem = {
        ...PROBLEM,
        problem_type: 'probeable_code',
        programming_language: 'java',
        probe_config: { function_signature: 'def f(n: int) -> int:' },
      }
      const starter = starterCode(problem, testI18n.global.t)
      expect(starter).toContain('public static int f(int n)')

      const hostState = ref<unknown>(null)
      const { wrapper } = mountProblem(problem, FeedbackStub, hostState)
      await wrapper.findComponent({ name: 'InputSelector' }).vm.$emit('update:modelValue', starter)
      hostState.value = stored('my java', { problem_type: 'probeable_code' })
      await nextTick()
      expect(value(wrapper)).toBe('my java')
      get.mockRestore()
      resetProgrammingLanguagesCache()
    })

    it('never overwrites what the visitor already typed', async () => {
      const hostState = ref<unknown>(null)
      const { wrapper } = mountProblem(PROBLEM, FeedbackStub, hostState)
      await wrapper.findComponent({ name: 'InputSelector' }).vm.$emit('update:modelValue', 'my own words')
      hostState.value = stored('stored answer')
      await nextTick()
      expect(value(wrapper)).toBe('my own words')
    })

    it.each([
      ['another problem', stored('x', { problem: 'other-problem' })],
      ['another type', stored('x', { problem_type: 'prompt' })],
      ['another version', stored('x', { v: 2 })],
      ['no answer', stored('x', { answer: null })],
      ['not a state', 'not json'],
    ])('ignores a state of %s', (_label, state) => {
      const { wrapper } = mountProblem(PROBLEM, FeedbackStub, ref(state))
      expect(value(wrapper)).toBe('')
    })
  })

  describe('with the last submission (after PrairieLearn reloaded the page)', () => {
    const LAST = {
      submission_id: 's1',
      score: 50,
      user_input: 'my last answer',
      result: { variations: [{ code: 'a' }], test_results: [{ success: true }, { success: false }] },
    }

    type Restorable = { restore: (last: unknown) => boolean }

    it('shows its answer and result, and reports nothing to the host', async () => {
      const { wrapper, bridge } = mountProblem()
      expect((wrapper.vm as unknown as Restorable).restore(LAST)).toBe(true)
      await flushPromises()
      expect(wrapper.find('.submit-stub').attributes('data-value')).toBe('my last answer')
      expect(wrapper.find('.feedback-stub').text()).toBe('false 1 1')
      expect(wrapper.find('.embed-results-empty').exists()).toBe(false)
      expect(bridge.reportScore).not.toHaveBeenCalled()
      expect(bridge.sendEvent).not.toHaveBeenCalled()
    })

    it('restores a Refute answer that comes without its outcome', async () => {
      const { wrapper } = mountProblem({ ...PROBLEM, problem_type: 'refute' })
      const last = { ...LAST, user_input: '{"x":-3}', result: {} }
      expect((wrapper.vm as unknown as Restorable).restore(last)).toBe(true)
      await flushPromises()
      expect(wrapper.find('.submit-stub').attributes('data-value')).toBe('{"x":-3}')
      expect(wrapper.find('.embed-results-empty').exists()).toBe(true)
    })

    it('does not overwrite what the student wrote meanwhile', async () => {
      const { wrapper } = mountProblem()
      wrapper.findComponent({ name: 'InputSelector' }).vm.$emit('update:modelValue', 'my own words')
      await nextTick()
      expect((wrapper.vm as unknown as Restorable).restore(LAST)).toBe(false)
      await nextTick()
      expect(wrapper.find('.submit-stub').attributes('data-value')).toBe('my own words')
      expect(wrapper.find('.feedback-stub').exists()).toBe(false)
    })
  })
})
