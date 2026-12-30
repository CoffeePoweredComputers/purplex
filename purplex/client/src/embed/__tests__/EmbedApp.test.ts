import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { h, ref, type Ref } from 'vue'
import { testI18n } from '@/test/setup'
import embedMessages from '@/i18n/locales/en/embed.json'
import EmbedApp from '../EmbedApp.vue'
import { DEFAULT_FRAME_HEIGHT } from '../embedLayout'
import { PROBLEM_URL } from '../embedSession'

const { bridge, useEmbedBridge } = vi.hoisted(() => {
  const bridge = {
    framed: true,
    hostState: { value: null },
    reportScore: vi.fn(),
    sendEvent: vi.fn(),
    requestFrameHeight: vi.fn(),
    growFrame: vi.fn(),
    dispose: vi.fn(),
  }
  return { bridge, useEmbedBridge: vi.fn((_options: unknown) => bridge) }
})
vi.mock('@/composables/useEmbedBridge', () => ({ useEmbedBridge }))

testI18n.global.mergeLocaleMessage('en', embedMessages)

const restore = vi.fn((_last: unknown) => true)
const EmbedProblemStub = {
  name: 'EmbedProblem',
  methods: { restore: (last: unknown) => restore(last) },
  props: {
    problem: { type: Object, required: true },
    bridge: { type: Object, required: true },
    scoreToken: { type: Function, required: false, default: undefined },
    ltiGrade: { type: Function, required: false, default: undefined },
    growFrame: { type: Boolean, required: false, default: false },
  },
  render(this: { problem: { slug: string } }) {
    return h('div', { class: 'problem-stub' }, this.problem.slug)
  },
}

function refusal(status: number, code?: string) {
  return Object.assign(new Error('refused'), { response: { status, data: { code } } })
}

function mountApp(grantConsent: () => Promise<void>, frameHeight?: number) {
  return mount(EmbedApp, {
    props: { session: { grantConsent }, ...(frameHeight ? { frameHeight } : {}) },
    global: { stubs: { EmbedProblem: EmbedProblemStub } },
  })
}

afterEach(() => {
  vi.restoreAllMocks()
  bridge.requestFrameHeight.mockClear()
})

describe('EmbedApp', () => {
  it('first shows the notice and nothing is requested before Start', () => {
    const grantConsent = vi.fn().mockResolvedValue(undefined)
    const get = vi.spyOn(axios, 'get')
    const wrapper = mountApp(grantConsent)

    const text = wrapper.text()
    expect(text).toContain('sent to an AI service')
    expect(text).toContain('not used for research')
    expect(text).toContain('deleted after 30 days')
    expect(wrapper.find('button').text()).toBe('Start')
    expect(grantConsent).not.toHaveBeenCalled()
    expect(get).not.toHaveBeenCalled()
    expect(wrapper.find('.problem-stub').exists()).toBe(false)
  })

  it('Start records consent, then loads and shows the problem', async () => {
    const order: string[] = []
    const grantConsent = vi.fn(() => {
      order.push('consent')
      return Promise.resolve()
    })
    const get = vi.spyOn(axios, 'get').mockImplementation((url: string) => {
      order.push(`get ${url}`)
      return Promise.resolve({ data: { slug: 'explain-me', problem_type: 'eipl' } })
    })
    const wrapper = mountApp(grantConsent)

    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(order).toEqual(['consent', `get ${PROBLEM_URL}`])
    expect(get).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.problem-stub').text()).toBe('explain-me')
    expect(wrapper.text()).not.toContain('Before you start')
  })

  it('does not load the problem when consent is refused', async () => {
    const get = vi.spyOn(axios, 'get')
    const wrapper = mountApp(vi.fn().mockRejectedValue(refusal(500)))
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(get).not.toHaveBeenCalled()
    expect(wrapper.find('[role="alert"]').text()).toBe('Something went wrong. Please try again.')
  })

  it('shows "Demo limit reached for today." on 429 demo_limit_reached', async () => {
    const wrapper = mountApp(vi.fn().mockRejectedValue(refusal(429, 'demo_limit_reached')))
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toBe('Demo limit reached for today.')
  })

  it('asks to try again later on 503 demo_unavailable', async () => {
    const wrapper = mountApp(vi.fn().mockRejectedValue(refusal(503, 'demo_unavailable')))
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toBe(
      'The demo is busy right now. Please try again later.'
    )
  })

  it('says so when the problem type is not available in the embed', async () => {
    // Every type there is today is embeddable; a future one is not until added.
    vi.spyOn(axios, 'get').mockResolvedValue({ data: { slug: 'p', problem_type: 'some_new_type' } })
    const wrapper = mountApp(vi.fn().mockResolvedValue(undefined))
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.problem-stub').exists()).toBe(false)
    expect(wrapper.find('[role="alert"]').text()).toBe('This problem type cannot be shown here yet.')
  })

  it('asks the host once, at load, for the default frame height', () => {
    mountApp(vi.fn().mockResolvedValue(undefined))
    expect(bridge.requestFrameHeight).toHaveBeenCalledTimes(1)
    expect(bridge.requestFrameHeight).toHaveBeenCalledWith(DEFAULT_FRAME_HEIGHT)
  })

  it('asks for the height it was given, and never again after Start', async () => {
    vi.spyOn(axios, 'get').mockResolvedValue({ data: { slug: 'p', problem_type: 'eipl' } })
    const wrapper = mountApp(vi.fn().mockResolvedValue(undefined), 700)
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.problem-stub').exists()).toBe(true)
    expect(bridge.requestFrameHeight.mock.calls).toEqual([[700]])
  })
})

describe('EmbedApp in a PrairieLearn embed', () => {
  const launch: Ref<string | null> = ref(null)
  const status = (aiRequired: boolean, aiGranted: boolean, decided: boolean) => ({
    ai_processing: { required: aiRequired, granted: aiGranted },
    research_use: { granted: false, decided },
  })

  function mountPl(session: Record<string, unknown>, launchTimeout = 20_000) {
    Object.assign(bridge, { launch })
    return mount(EmbedApp, {
      props: { session: { grantConsent: vi.fn(), ...session }, mode: 'pl', launchTimeout },
      global: { stubs: { EmbedProblem: EmbedProblemStub } },
    })
  }

  afterEach(() => {
    launch.value = null
    vi.useRealTimers()
  })

  it('shows no demo notice and waits for the launch', () => {
    const consentStatus = vi.fn()
    const wrapper = mountPl({ setLaunch: vi.fn(), consentStatus })
    expect(wrapper.text()).toContain('Connecting to PrairieLearn...')
    expect(wrapper.text()).not.toContain('not used for research')
    expect(consentStatus).not.toHaveBeenCalled()
  })

  it('opens the session from the launch and asks the consent the student has not given', async () => {
    const setLaunch = vi.fn()
    const consentStatus = vi.fn().mockResolvedValue(status(true, false, false))
    const recordConsent = vi.fn().mockResolvedValue(status(true, true, true))
    const scoreToken = vi.fn()
    vi.spyOn(axios, 'get').mockResolvedValue({ data: { slug: 'p1', problem_type: 'eipl' } })
    const wrapper = mountPl({ setLaunch, consentStatus, recordConsent, scoreToken })

    launch.value = 'pxl1.a.b'
    await flushPromises()
    expect(setLaunch).toHaveBeenCalledWith('pxl1.a.b')
    expect(wrapper.find('input[name="ai_processing"]').exists()).toBe(true)
    expect(wrapper.find('input[name="research_use"]').exists()).toBe(true)
    const button = wrapper.find('button[type="submit"]')
    // AI processing is needed for this problem: Continue waits for it, and
    // the card says so.
    expect(button.attributes('disabled')).toBeDefined()
    const needed = 'Tick the AI analysis box to continue.'
    expect(wrapper.text()).toContain(needed)
    // An explanation is not code.
    expect(wrapper.text()).toContain('Allow AI analysis of my answers')
    expect(wrapper.text()).not.toMatch(/code/i)

    await wrapper.find('input[name="ai_processing"]').setValue(true)
    expect(button.attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).not.toContain(needed)
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    // Research left unticked: recorded as a refusal, and the work goes on.
    expect(recordConsent).toHaveBeenCalledWith({ ai_processing: true, research_use: false })
    const stub = wrapper.findComponent(EmbedProblemStub)
    expect(stub.exists()).toBe(true)
    expect(stub.props('scoreToken')).toBe(scoreToken)
  })

  it('asks nothing of a student who already answered', async () => {
    const recordConsent = vi.fn()
    vi.spyOn(axios, 'get').mockResolvedValue({ data: { slug: 'p1', problem_type: 'debug_fix' } })
    const wrapper = mountPl({
      setLaunch: vi.fn(),
      consentStatus: vi.fn().mockResolvedValue(status(false, false, true)),
      recordConsent,
    })
    launch.value = 'pxl1.a.b'
    await flushPromises()
    expect(recordConsent).not.toHaveBeenCalled()
    expect(wrapper.find('.problem-stub').exists()).toBe(true)
  })

  describe('the last submission', () => {
    function mountReturning(lastSubmission: () => Promise<unknown>) {
      restore.mockReset().mockReturnValue(true)
      bridge.sendEvent.mockClear()
      vi.spyOn(axios, 'get').mockResolvedValue({ data: { slug: 'p1', problem_type: 'debug_fix' } })
      const wrapper = mountPl({
        setLaunch: vi.fn(),
        consentStatus: vi.fn().mockResolvedValue(status(false, false, true)),
        lastSubmission,
      })
      launch.value = 'pxl1.a.b'
      return wrapper
    }
    const LOADED = { problem_type: 'debug_fix' }

    it('does not hold up the problem, and is named in "loaded" once it shows', async () => {
      let arrive: (last: unknown) => void = () => {}
      const wrapper = mountReturning(() => new Promise(resolve => (arrive = resolve)))
      await flushPromises()
      expect(wrapper.findComponent(EmbedProblemStub).props('growFrame')).toBe(true)
      expect(bridge.sendEvent).not.toHaveBeenCalled()

      arrive({ submission_id: 's1' })
      await flushPromises()
      expect(restore).toHaveBeenCalledWith({ submission_id: 's1' })
      expect(bridge.sendEvent.mock.calls).toEqual([['loaded', { ...LOADED, submission_id: 's1' }]])
    })

    it.each([
      ['there is none', () => Promise.resolve(null), true],
      ['it fails to load', () => Promise.reject(refusal(500)), true],
      ['the student has already started', () => Promise.resolve({ submission_id: 's1' }), false],
    ])('names none when %s', async (_label, lastSubmission, taken) => {
      const wrapper = mountReturning(lastSubmission)
      restore.mockReturnValue(taken)
      await flushPromises()
      expect(wrapper.find('.problem-stub').exists()).toBe(true)
      expect(bridge.sendEvent.mock.calls).toEqual([['loaded', LOADED]])
    })
  })

  it('asks only about research when the problem needs no AI', async () => {
    const recordConsent = vi.fn().mockResolvedValue(status(false, false, true))
    vi.spyOn(axios, 'get').mockResolvedValue({ data: { slug: 'p1', problem_type: 'debug_fix' } })
    const wrapper = mountPl({
      setLaunch: vi.fn(),
      consentStatus: vi.fn().mockResolvedValue(status(false, false, false)),
      recordConsent,
    })
    launch.value = 'pxl1.a.b'
    await flushPromises()
    expect(wrapper.find('input[name="ai_processing"]').exists()).toBe(false)
    await wrapper.find('input[name="research_use"]').setValue(true)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(recordConsent).toHaveBeenCalledWith({ research_use: true })
  })

  it('says the launch was not accepted', async () => {
    const wrapper = mountPl({
      setLaunch: vi.fn(),
      consentStatus: vi.fn().mockRejectedValue(refusal(403, 'invalid_launch')),
    })
    launch.value = 'pxl1.a.b'
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toBe(
      'This page could not confirm who you are. Reload the page to try again.'
    )
  })

  it('tells the visitor to open it from PrairieLearn when no launch comes', async () => {
    vi.useFakeTimers()
    const wrapper = mountPl({ setLaunch: vi.fn(), consentStatus: vi.fn() }, 1000)
    await vi.advanceTimersByTimeAsync(1001)
    expect(wrapper.find('[role="alert"]').text()).toBe(
      'Open this problem from its PrairieLearn page.'
    )
  })
})

describe('EmbedApp in an LTI embed', () => {
  const answered = {
    ai_processing: { required: false, granted: false },
    research_use: { granted: false, decided: true },
  }

  function mountLti(props: Record<string, unknown> = {}, session: Record<string, unknown> = {}) {
    return mount(EmbedApp, {
      props: {
        session: {
          grantConsent: vi.fn(),
          setLaunch: vi.fn(),
          consentStatus: vi.fn().mockResolvedValue(answered),
          ...session,
        },
        mode: 'lti',
        takeLaunch: () => Promise.resolve({ launch: 'code', state: 'the-state' }),
        ...props,
      },
      global: { stubs: { EmbedProblem: EmbedProblemStub } },
    })
  }

  it('starts from the launch it was opened with, without a notice', async () => {
    vi.spyOn(axios, 'get').mockResolvedValue({ data: { slug: 'p1', problem_type: 'debug_fix' } })
    const setLaunch = vi.fn()
    const ltiGrade = vi.fn()
    const wrapper = mountLti({}, { setLaunch, scoreToken: vi.fn(), ltiGrade })
    expect(wrapper.text()).toBe('Loading problem...')
    await flushPromises()
    expect(setLaunch).toHaveBeenCalledWith('code', 'the-state')
    const stub = wrapper.findComponent(EmbedProblemStub)
    expect(stub.props('growFrame')).toBe(true)
    // Scores go from our server to the course site, never through the page:
    // it only asks whether they arrived.
    expect(stub.props('scoreToken')).toBeUndefined()
    expect(stub.props('ltiGrade')).toBe(ltiGrade)
  })

  it('takes no PrairieLearn launch and speaks no SPLICE', () => {
    mountLti()
    expect(useEmbedBridge).toHaveBeenLastCalledWith({ acceptLaunch: false, splice: false })
  })

  const undecided = () =>
    vi.fn().mockResolvedValue({ ...answered, research_use: { granted: false, decided: false } })
  const gradeIs = (state: string) => vi.fn().mockResolvedValue({ state, score: null })
  const SCORE_SENT = 'Your best score is sent to your course site.'

  it('asks for consent in words that name no platform', async () => {
    const wrapper = mountLti({}, { consentStatus: undecided(), ltiGrade: gradeIs('none') })
    await flushPromises()
    expect(wrapper.text()).toContain('recorded under your course site account')
    expect(wrapper.text()).toContain(SCORE_SENT)
    expect(wrapper.text()).toContain('sends your name or email')
    expect(wrapper.text()).not.toContain('PrairieLearn')
    expect(wrapper.find('input[name="research_use"]').exists()).toBe(true)
  })

  it.each([
    ['preview', 'Preview: no score is sent to your course site.'],
    ['unavailable', 'no score is sent to your course site.'],
  ])('claims no score where none is sent (%s)', async (state, text) => {
    const wrapper = mountLti({}, { consentStatus: undecided(), ltiGrade: gradeIs(state) })
    await flushPromises()
    expect(wrapper.text()).toContain('recorded under your course site account')
    expect(wrapper.text()).toContain(text)
    expect(wrapper.text()).not.toContain(SCORE_SENT)
    expect(wrapper.text()).not.toContain('score count')
    expect(wrapper.find('input[name="research_use"]').exists()).toBe(true)
  })

  it.each([
    ['preview', false],
    ['none', true],
  ])('sends a student, not a teacher, to their instructor about AI (%s)', async (state, sent) => {
    const consentStatus = vi.fn().mockResolvedValue({
      ...answered,
      ai_processing: { required: true, granted: false },
    })
    const wrapper = mountLti({}, { consentStatus, ltiGrade: gradeIs(state) })
    await flushPromises()
    expect(wrapper.text()).toContain('Tick the AI analysis box to continue.')
    expect(wrapper.text().includes('talk to your instructor')).toBe(sent)
    expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeDefined()
  })

  it('says nothing about scores when it cannot know', async () => {
    const ltiGrade = vi.fn().mockRejectedValue(new Error('down'))
    const wrapper = mountLti({}, { consentStatus: undecided(), ltiGrade })
    await flushPromises()
    expect(wrapper.find('input[name="research_use"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('sent to your course site')
  })

  it('says where to open it when no course site opened it', async () => {
    const consentStatus = vi.fn()
    const wrapper = mountLti({ takeLaunch: () => Promise.resolve(null) }, { consentStatus })
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toBe(
      'Open this problem from its page on your course site.'
    )
    expect(consentStatus).not.toHaveBeenCalled()
  })

  it.each([
    ['launch', 'This page could not confirm who you are. Reload the page to try again.'],
    ['notFound', 'This problem is not available.'],
  ])('says why the server refused the launch (%s)', async (refusal, text) => {
    const takeLaunch = vi.fn()
    const wrapper = mountLti({ refusal, takeLaunch })
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toBe(text)
    expect(takeLaunch).not.toHaveBeenCalled()
  })
})
