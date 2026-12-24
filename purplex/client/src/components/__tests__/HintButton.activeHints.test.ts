import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import HintButton from '../HintButton.vue'
import { problemService } from '../../services/problemService'

vi.mock('@/services/problemService', () => ({
  problemService: {
    getHints: vi.fn(),
    getHintContent: vi.fn(),
  },
}))

vi.mock('@/composables/useNotification', () => ({
  useNotification: () => ({ notify: { info: vi.fn(), error: vi.fn(), success: vi.fn() } }),
}))

async function mountOpenMenu(activeHintTypes: string[] = []) {
  const wrapper = mount(HintButton, { props: { problemSlug: 'p1', activeHintTypes } })
  await flushPromises()
  await wrapper.find('.hint-button').trigger('click')
  return wrapper
}

type Wrapper = Awaited<ReturnType<typeof mountOpenMenu>>

const checkbox = (wrapper: Wrapper) => wrapper.find<HTMLInputElement>('#hint-toggle-variable_fade')

/** A real click: the browser flips the checkbox, then fires change. */
async function clickToggle(wrapper: Wrapper): Promise<void> {
  const input = checkbox(wrapper)
  input.element.checked = !input.element.checked
  await input.trigger('change')
  await flushPromises()
}

describe('HintButton: the toggle shows what is applied to the code (#127)', () => {
  beforeEach(() => {
    vi.mocked(problemService.getHints).mockResolvedValue({
      available_hints: [{ type: 'variable_fade', unlocked: true, title: 'Variable Fade', description: '' }],
      hints_used: [],
    } as never)
    vi.mocked(problemService.getHintContent).mockResolvedValue({
      type: 'variable_fade',
      content: { mappings: [{ from: 'a', to: 'b' }] },
    } as never)
  })

  it('stays off when the parent does not apply the hint, and can be tried again', async () => {
    const wrapper = await mountOpenMenu()

    await clickToggle(wrapper)
    expect(checkbox(wrapper).element.checked).toBe(false)
    expect(wrapper.find('.hint-item.active').exists()).toBe(false)

    await clickToggle(wrapper)
    expect(wrapper.emitted('hint-toggled')).toMatchObject([[{ isActive: true }], [{ isActive: true }]])
  })

  it('stays off when the hint content cannot be loaded', async () => {
    vi.mocked(problemService.getHintContent).mockRejectedValue({ status: 500 })
    const wrapper = await mountOpenMenu()

    await clickToggle(wrapper)
    expect(wrapper.emitted('hint-toggled')).toBeUndefined()
    expect(checkbox(wrapper).element.checked).toBe(false)
  })

  it('goes on when the parent applies the hint', async () => {
    const wrapper = await mountOpenMenu()
    await clickToggle(wrapper)
    await wrapper.setProps({ activeHintTypes: ['variable_fade'] })
    expect(checkbox(wrapper).element.checked).toBe(true)
    expect(wrapper.find('.hint-item.active').exists()).toBe(true)
  })

  it('shows a hint the parent restored as on, and the next click removes it', async () => {
    const wrapper = await mountOpenMenu(['variable_fade'])
    expect(checkbox(wrapper).element.checked).toBe(true)

    await clickToggle(wrapper)
    expect(wrapper.emitted('hint-toggled')).toEqual([
      [{ hintType: 'variable_fade', isActive: false, hintData: null }],
    ])
  })
})
