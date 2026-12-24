import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import InputSelector from '../InputSelector.vue'
import { useProbeState } from '../inputs/shared/useProbeState'
import type { ActivityProblem } from '../types'

vi.mock('axios')

const problem = {
  slug: 'p',
  probe_config: { function_signature: 'def f(x: int) -> int' },
} as unknown as ActivityProblem

// A stand-in probeable input that asks one question as soon as it is mounted
vi.mock('../index', async () => {
  const { defineComponent, onMounted } = await import('vue')
  const Probing = defineComponent({
    props: { problem: { type: Object, required: true } },
    setup(props) {
      const state = useProbeState(props.problem as ActivityProblem)
      onMounted(() => {
        state.setArgsLine('5')
        void state.executeProbe()
      })
      return () => null
    },
  })
  return { getActivityInput: () => Probing, isActivityTypeRegistered: () => true }
})

describe('InputSelector', () => {
  it.each([
    ['CS1', { input: { x: 5 }, course_id: 'CS1' }],
    [null, { input: { x: 5 } }],
  ])('a question asked in course %s says so', async (courseId, body) => {
    vi.mocked(axios.get).mockResolvedValue({ data: { can_probe: true, mode: 'explore' } })
    vi.mocked(axios.post).mockResolvedValue({ data: { success: true, result: 1 } })
    mount(InputSelector, {
      props: { activityType: 'probeable_code', modelValue: '', problem, courseId },
    })
    await flushPromises()
    expect(axios.post).toHaveBeenLastCalledWith('/api/problems/p/probe/', body)
  })
})
