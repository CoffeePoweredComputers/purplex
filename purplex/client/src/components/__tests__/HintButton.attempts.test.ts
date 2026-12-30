import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import HintButton from '../HintButton.vue'
import { problemService } from '../../services/problemService'

vi.mock('@/services/problemService', () => ({
  problemService: { getHints: vi.fn(), getHintContent: vi.fn() },
}))

const hint = (type: string, min_attempts: number, attempts: number) => ({
  type, title: type, description: '', min_attempts, unlocked: attempts >= min_attempts,
})

async function openMenu(attempts: number, required: Record<string, number>) {
  vi.mocked(problemService.getHints).mockResolvedValue({
    available_hints: Object.entries(required).map(([type, min]) => hint(type, min, attempts)),
    hints_used: [],
  } as never)
  const wrapper = mount(HintButton, { props: { problemSlug: 'p1', currentAttempts: attempts } })
  await flushPromises()
  await wrapper.find('.hint-button').trigger('click')
  return wrapper
}

describe('HintButton: attempts a locked hint needs', () => {
  it('are the ones the instructor set', async () => {
    const wrapper = await openMenu(0, { subgoal_highlight: 0, variable_fade: 5, suggested_trace: 1 })
    expect(wrapper.findAll('.hint-requirement').map(p => p.text()))
      .toEqual(['Requires 5 attempts (0/5)', 'Requires 1 attempts (0/1)'])
    expect(wrapper.find('.hint-note').text()).toBe('Next hint unlocks after 1 attempts')
  })

  it('are not mentioned once every hint is unlocked', async () => {
    const wrapper = await openMenu(1, { subgoal_highlight: 0, suggested_trace: 1 })
    expect(wrapper.find('.hint-attempts').exists()).toBe(true)
    expect(wrapper.find('.hint-note').exists()).toBe(false)
  })
})
