import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { h } from 'vue'
import { testI18n } from '@/test/setup'
import embedMessages from '@/i18n/locales/en/embed.json'
import EmbedApp from '../EmbedApp.vue'
import { DEFAULT_FRAME_HEIGHT } from '../embedLayout'
import { PROBLEM_URL } from '../embedSession'

const { bridge } = vi.hoisted(() => ({
  bridge: {
    framed: true,
    hostState: { value: null },
    reportScore: vi.fn(),
    sendEvent: vi.fn(),
    requestFrameHeight: vi.fn(),
    dispose: vi.fn(),
  },
}))
vi.mock('@/composables/useEmbedBridge', () => ({ useEmbedBridge: () => bridge }))

testI18n.global.mergeLocaleMessage('en', embedMessages)

const EmbedProblemStub = {
  name: 'EmbedProblem',
  props: { problem: { type: Object, required: true }, bridge: { type: Object, required: true } },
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
