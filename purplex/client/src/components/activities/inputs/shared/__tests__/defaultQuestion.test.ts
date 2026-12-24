/** The question the box starts with: how it is written, and when it is filled in. */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import axios from 'axios'
import { formatArgsLine } from '../probeArgs'
import { useProbeState } from '../useProbeState'
import ProbeableCodeInput from '../../ProbeableCodeInput.vue'
import ProbeableSpecInput from '../../ProbeableSpecInput.vue'
import type { ActivityProblem } from '../../../types'
import { withSetup } from '@/test/setup'

vi.mock('axios')

const SIGNATURE = 'def f(xs: list[int], label: str) -> str:'
const DEFAULT = { xs: [1, 2], label: 'a' }
const UNLIMITED = { mode: 'explore', remaining: null, used: 0, can_probe: true }
const TIMED = { mode: 'timed', remaining: 3, used: 0, can_probe: true, max_probes: 3, refill_seconds: 60 }

function makeProblem(overrides: Record<string, unknown> = {}, language?: string): ActivityProblem {
  return {
    slug: 'p',
    problem_type: 'probeable_code',
    programming_language: language,
    probe_config: {
      function_signature: SIGNATURE,
      function_name: 'f',
      default_input: DEFAULT,
      ...overrides,
    },
  } as unknown as ActivityProblem
}

function serve(status: unknown, history: unknown[] = []) {
  vi.mocked(axios.get).mockImplementation((url: string) =>
    Promise.resolve({ data: url.includes('/history/') ? { history } : status })
  )
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('formatArgsLine', () => {
  const params = (type: string) => [{ name: 'v', type }]

  it.each<[string, unknown, string | null, string]>([
    ['bool', true, null, 'True'],
    ['bool', true, 'java', 'true'],
    ['bool', false, 'c', 'false'],
    ['list[bool]', [true, false], null, '[True, False]'],
    ['list[str]', ["it's", 'b"c'], null, `["it's", 'b"c']`],
    ['list[str]', ['a'], 'java', '{"a"}'],
    ['str', 'é, "x"\n', null, String.raw`"é, \"x\"\n"`],
    ['str', '', null, '""'],
    ['float', 0.5, null, '0.5'],
    ['dict[str, int]', { a: 1 }, null, "{'a': 1}"],
    ['dict[int, str]', { 1: 'a' }, null, '{1: "a"}'],
    ['Optional[int]', null, null, 'None'],
    ['list[float]', [1e16, 0.5, 2], null, '[1e+16, 0.5, 2]'],
    ['list[float]', [1e16, 0.5], 'java', '{10000000000000000, 0.5}'],
    ['dict[str, float]', { a: -1e16 }, null, "{'a': -1e+16}"],
    ['dict[bool, int]', { true: 1, false: 0 }, null, '{True: 1, False: 0}'],
  ])('%s %j in %s', (type, value, language, text) => {
    expect(formatArgsLine({ v: value }, params(type), language)).toBe(text)
  })

  it('gives nothing for a value that does not read back the same', () => {
    expect(formatArgsLine({ v: 2 ** 60 }, params('int'))).toBe('')
    expect(formatArgsLine({ v: 'a' }, params('int'))).toBe('')
    expect(formatArgsLine({ v: [2 ** 60] }, params('list[int]'))).toBe('')
    expect(formatArgsLine({ v: { yes: 1 } }, params('dict[bool, int]'))).toBe('')
    expect(formatArgsLine({}, params('int'))).toBe('')
  })
})

describe('the default question', () => {
  it.each([
    [undefined, '[1, 2], "a"'],
    ['java', '{1, 2}, "a"'],
    ['c', '{1, 2}, "a"'],
  ])('is in the box on the first visit and asked only by the student (%s)', async (language, text) => {
    serve(UNLIMITED)
    vi.mocked(axios.post).mockResolvedValue({ data: { success: true, result: 'r' } })
    const state = withSetup(() => useProbeState(makeProblem({}, language)))
    await flushPromises()
    expect(state.argsLine.value).toBe(text)
    expect(state.hasValidInputs.value).toBe(true)
    expect(axios.post).not.toHaveBeenCalled()

    await state.executeProbe()
    expect(axios.post).toHaveBeenCalledWith('/api/problems/p/probe/', { input: DEFAULT })
  })

  it('is left out when there is none', async () => {
    serve(UNLIMITED)
    const state = withSetup(() => useProbeState(makeProblem({ default_input: null })))
    await flushPromises()
    expect(state.argsLine.value).toBe('')
  })

  it('is left out once the student has asked something', async () => {
    serve(UNLIMITED, [{ input: { xs: [], label: 'z' }, output: 'r' }])
    const state = withSetup(() => useProbeState(makeProblem()))
    await flushPromises()
    expect(state.argsLine.value).toBe('')
  })

  it('does not replace what the student typed while the page loaded', async () => {
    serve(UNLIMITED)
    const state = withSetup(() => useProbeState(makeProblem()))
    state.setArgsLine('[9]')
    await flushPromises()
    expect(state.argsLine.value).toBe('[9]')
  })

  it.each([
    ['ProbeableCodeInput', ProbeableCodeInput],
    ['ProbeableSpecInput', ProbeableSpecInput],
  ])('stays out of the empty line of %s once the student is in it', async (_name, component) => {
    serve(UNLIMITED)
    const wrapper = mount(component, {
      props: { problem: makeProblem(), modelValue: '' } as never,
      global: { stubs: { Editor: true } },
    })
    const line = wrapper.find('#probe-args')
    await line.trigger('focus')
    await flushPromises()
    expect(line.text()).toBe('')

    // The next problem's line has not been used yet
    await wrapper.setProps({ problem: { ...makeProblem(), slug: 'q' } } as never)
    await flushPromises()
    expect(line.text()).toBe('[1, 2], "a"')
  })

  it('stays out when the student typed and emptied the line again', async () => {
    serve(UNLIMITED)
    const state = withSetup(() => useProbeState(makeProblem()))
    state.markArgsTouched()
    state.setArgsLine('[9]')
    state.setArgsLine('')
    await flushPromises()
    expect(state.argsLine.value).toBe('')
  })

  it('is the next problem\'s own after moving to it', async () => {
    serve(UNLIMITED)
    const box = reactive({ problem: makeProblem() })
    const state = withSetup(() => useProbeState(() => box.problem))
    await flushPromises()
    box.problem = {
      ...makeProblem({ default_input: { x: 7 }, function_signature: 'def g(x: int) -> int' }),
      slug: 'q',
    }
    await flushPromises()
    expect(state.argsLine.value).toBe('7')
  })

  it('is called free only under a limit, and only while it is in the box', async () => {
    serve(TIMED)
    const state = withSetup(() => useProbeState(makeProblem()))
    await flushPromises()
    expect(state.probeStatusHint.value).toBe('This starting question is free.')
    state.setArgsLine('[1], "a"')
    expect(state.probeStatusHint.value).toBe('')

    serve(UNLIMITED)
    const unlimited = withSetup(() => useProbeState(makeProblem()))
    await flushPromises()
    expect(unlimited.probeStatusHint.value).toBe('')
  })

  it('is not called free next to the demo limit', async () => {
    serve(TIMED)
    vi.mocked(axios.post).mockRejectedValue({
      isAxiosError: true,
      response: { status: 429, data: { code: 'demo_limit_reached' } },
    })
    const state = withSetup(() => useProbeState(makeProblem()))
    await flushPromises()
    await state.executeProbe()
    expect(state.probeError.value).toBeTruthy()
    expect(state.probeRule.value).toBe('')
    expect(state.probeStatusHint.value).toBe('')
  })

  it.each([
    ['ProbeableCodeInput', ProbeableCodeInput],
    ['ProbeableSpecInput', ProbeableSpecInput],
  ])('can be asked in %s with no question left; another cannot', async (_name, component) => {
    const used = { mode: 'cooldown', remaining: 0, used: 2, can_probe: false, submissions_to_next_refill: 1 }
    serve(used)
    vi.mocked(axios.post).mockResolvedValue({
      data: { success: true, result: 'r', is_default: true, probe_status: used },
    })
    const wrapper = mount(component, {
      props: { problem: makeProblem(), modelValue: '' } as never,
      global: { stubs: { Editor: true } },
    })
    await flushPromises()
    const button = wrapper.find('.probe-btn')
    expect(button.attributes('disabled')).toBeUndefined()
    expect(button.attributes('title')).not.toBe(wrapper.vm.$t('problems.probe.tooltipExhausted'))
    expect(wrapper.find('.probe-status-hint').text()).toBe('This starting question is free.')
    // The line stays locked: any other question would be refused
    expect(wrapper.find('#probe-args').attributes('contenteditable')).toBe('false')

    await button.trigger('click')
    await flushPromises()
    expect(axios.post).toHaveBeenCalledWith('/api/problems/p/probe/', { input: DEFAULT })
    expect(wrapper.find('.fn-result').text()).toBe('"r"')
    expect(button.attributes('disabled')).toBeDefined()
    expect(wrapper.find('.probe-status-hint').text()).toContain('No questions left')
  })

  it('does not let another question through with none left', async () => {
    serve({ mode: 'timed', remaining: 0, used: 3, can_probe: false, seconds_to_next_probe: 60 })
    const state = withSetup(() => useProbeState(makeProblem()))
    await flushPromises()
    expect(state.canAsk.value).toBe(true)
    state.setArgsLine('[3], "b"')
    expect(state.canAsk.value).toBe(false)
    await state.executeProbe()
    expect(axios.post).not.toHaveBeenCalled()
  })

  it('says why it failed, also with no question left', async () => {
    const none = { mode: 'timed', remaining: 0, used: 3, can_probe: false, seconds_to_next_probe: 60 }
    serve(none)
    vi.mocked(axios.post).mockResolvedValue({
      data: { success: false, error: 'Too slow', is_default: true, probe_status: none },
    })
    const state = withSetup(() => useProbeState(makeProblem()))
    await flushPromises()
    await state.executeProbe()
    expect(state.probeError.value).toBe('Too slow')
  })

  it.each([
    ['ProbeableCodeInput', ProbeableCodeInput],
    ['ProbeableSpecInput', ProbeableSpecInput],
  ])('shows in the call line of %s', async (_name, component) => {
    serve(UNLIMITED)
    const wrapper = mount(component, {
      props: { problem: makeProblem(), modelValue: '' } as never,
      global: { stubs: { Editor: true } },
    })
    await flushPromises()
    expect(wrapper.find('#probe-args').text()).toBe('[1, 2], "a"')
    expect(wrapper.find('.probe-btn').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('.fn-result').text()).toBe('?')
  })
})
