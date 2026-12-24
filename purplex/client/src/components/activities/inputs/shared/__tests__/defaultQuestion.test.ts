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
  ])('%s %j in %s', (type, value, language, text) => {
    expect(formatArgsLine({ v: value }, params(type), language)).toBe(text)
  })

  it('gives nothing for a value that does not read back the same', () => {
    expect(formatArgsLine({ v: 2 ** 60 }, params('int'))).toBe('')
    expect(formatArgsLine({ v: 'a' }, params('int'))).toBe('')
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
