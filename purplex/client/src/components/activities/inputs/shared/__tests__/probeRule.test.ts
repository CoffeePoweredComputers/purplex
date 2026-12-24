/** The rule line, the countdown of a timed refill, and coming back by itself. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import axios from 'axios'
import { useProbeState } from '../useProbeState'
import { balanceAfter, formatCountdown } from '../probeRule'
import ProbePanel from '../ProbePanel.vue'
import type { ActivityProblem, ProbeStatus } from '../../../types'
import embedMessages from '@/i18n/locales/en/embed.json'
import { testI18n, withSetup } from '@/test/setup'

vi.mock('axios')

const timed = (overrides: Partial<ProbeStatus> = {}): ProbeStatus => ({
  mode: 'timed',
  remaining: 0,
  used: 3,
  can_probe: false,
  message: 'backend English text',
  max_probes: 3,
  refill_seconds: 60,
  seconds_to_next_probe: 42,
  ...overrides,
})

const cooldown = (overrides: Partial<ProbeStatus> = {}): ProbeStatus => ({
  mode: 'cooldown',
  remaining: 5,
  used: 0,
  can_probe: true,
  message: 'backend English text',
  max_probes: 5,
  cooldown_attempts: 1,
  cooldown_refill: 3,
  submissions_to_next_refill: null,
  ...overrides,
})

const problem = (config: Record<string, unknown> = {}) => ({
  slug: 'rule-probe',
  probe_config: { function_signature: 'def f(x: int) -> int', ...config },
}) as unknown as ActivityProblem

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
  vi.clearAllMocks()
})

async function setup(status: unknown, config: Record<string, unknown> = {}) {
  vi.mocked(axios.get).mockResolvedValue({ data: status })
  const state = withSetup(() => useProbeState(problem(config)))
  await flushPromises()
  return state
}

describe('balanceAfter', () => {
  it.each([
    [0, 0, 42],
    [41_999, 0, 1],
    [42_000, 1, 60],
    [101_999, 1, 1],
    [102_000, 2, 60],
    [162_000, 3, null],
    [9_999_999, 3, null],
    [-5_000, 0, 42], // the computer's clock was set back
  ])('%i ms later: %i left, next in %s', (elapsed, remaining, secondsToNext) => {
    expect(balanceAfter(timed(), elapsed)).toEqual({ remaining, secondsToNext })
  })

  it('does nothing in the other modes', () => {
    expect(balanceAfter(cooldown({ remaining: 0 }), 1e9)).toEqual({ remaining: 0, secondsToNext: null })
  })
})

it('formats the countdown as minutes and seconds', () => {
  expect([0, 9, 42, 60, 95, 1800].map(formatCountdown)).toEqual([
    '0:00', '0:09', '0:42', '1:00', '1:35', '30:00',
  ])
})

describe('rule text', () => {
  it.each([
    ['unlimited', { mode: 'explore', remaining: null, can_probe: true }, 'Unlimited questions'],
    ['timed, full', timed({ remaining: 3, can_probe: true, seconds_to_next_probe: null }),
      '3 questions; one comes back every 60 s'],
    ['timed, one used', timed({ remaining: 2, can_probe: true }),
      '3 questions; one comes back every 60 s (next in 0:42)'],
    ['timed, minutes', timed({ remaining: 3, can_probe: true, refill_seconds: 300, seconds_to_next_probe: null }),
      '3 questions; one comes back every 5 min'],
    ['timed, a single question', timed({ max_probes: 1 }),
      '1 question; it comes back after 60 s (next in 0:42)'],
    ['cooldown', cooldown(), '5 questions; submitting gives 3 back'],
    ['cooldown over several submissions', cooldown({ cooldown_attempts: 2 }),
      '5 questions; every 2 submissions give 3 back'],
  ])('%s', async (_name, status, text) => {
    expect((await setup(status)).probeRule.value).toBe(text)
  })

  it('comes from the problem when the status cannot be loaded', async () => {
    vi.mocked(axios.get).mockRejectedValue(new Error('offline'))
    const state = withSetup(() =>
      useProbeState(problem({ mode: 'timed', max_probes: 4, refill_seconds: 90 }))
    )
    await flushPromises()
    expect(state.probeRule.value).toBe('4 questions; one comes back every 90 s')
  })
})

describe('timed refill', () => {
  it('counts down and allows asking again without a request', async () => {
    const state = await setup(timed())
    const requests = vi.mocked(axios.get).mock.calls.length
    expect(state.canProbe.value).toBe(false)
    expect(state.probeStatusClass.value).toBe('status-exhausted')

    vi.advanceTimersByTime(41_000)
    expect(state.canProbe.value).toBe(false)
    expect(state.probeRule.value).toContain('(next in 0:01)')

    vi.advanceTimersByTime(1_000)
    expect(state.canProbe.value).toBe(true)
    expect(state.probeCountDisplay.value).toBe('1 left')
    expect(state.probeStatusClass.value).toBe('status-available')
    expect(vi.mocked(axios.get).mock.calls.length).toBe(requests)
  })

  it('stops ticking when full', async () => {
    const state = await setup(timed())
    await nextTick()
    expect(vi.getTimerCount()).toBe(1)
    await vi.advanceTimersByTimeAsync(162_000)
    expect(state.probeCountDisplay.value).toBe('3 left')
    expect(state.probeRule.value).toBe('3 questions; one comes back every 60 s')
    expect(vi.getTimerCount()).toBe(0)
  })

  it('shows no error for a refusal the rule already explains', async () => {
    const state = await setup(timed({ remaining: 1, can_probe: true }))
    vi.mocked(axios.post).mockResolvedValue({
      data: { success: false, error: 'No questions left.', probe_status: timed() },
    })
    state.setArgsLine('5')
    await state.executeProbe()
    expect(state.probeError.value).toBeNull()
    expect(state.canProbe.value).toBe(false)
  })
})

describe('demo limit', () => {
  it('replaces the rule and the reminder, which would contradict it', async () => {
    // Loaded by the embed page only, the one place a demo limit exists
    testI18n.global.mergeLocaleMessage('en', embedMessages)
    const state = await setup({ mode: 'explore', remaining: null, can_probe: true, reminder_due: true })
    expect(state.reminderDue.value).toBe(true)
    vi.mocked(axios.post).mockRejectedValue({
      response: { status: 429, data: { code: 'demo_limit_reached', error: 'English' } },
    })
    state.setArgsLine('5')
    await state.executeProbe()
    expect(state.probeError.value).toBe('Demo limit reached for today.')
    expect(state.probeRule.value).toBe('')
    expect(state.reminderDue.value).toBe(false)
  })
})

describe('ProbePanel', () => {
  const mountPanel = (overrides: Record<string, unknown> = {}) => mount(ProbePanel, {
    props: {
      functionName: 'f',
      probeStatusClass: 'status-exhausted',
      probeCountDisplay: '0 left',
      probeRule: '3 questions; one comes back every 60 s (next in 0:42)',
      probeParams: [{ name: 'x', type: 'int' }],
      argsLine: '5',
      lineError: null,
      canProbe: false,
      isExecuting: false,
      hasValidInputs: true,
      inputErrors: {},
      probeHistory: [],
      probeError: null,
      isDuplicate: false,
      cachedResult: null,
      formatFunctionCall: () => 'f(5)',
      formatOutput: String,
      ...overrides,
    },
  })

  it('shows the rule outside any live region', () => {
    const rule = mountPanel().find('.probe-rule')
    expect(rule.text()).toBe('3 questions; one comes back every 60 s (next in 0:42)')
    expect(rule.element.closest('[aria-live], [role="status"]')).toBeNull()
  })

  it('tells a screen reader once that asking is possible again', async () => {
    const wrapper = mountPanel()
    expect(wrapper.find('[role="status"]').text()).toBe('')
    await wrapper.setProps({ canProbe: true })
    expect(wrapper.find('[role="status"]').text()).toBe('You can ask the client again.')
    await wrapper.setProps({ canProbe: false })
    expect(wrapper.find('[role="status"]').text()).toBe('')
  })
})
