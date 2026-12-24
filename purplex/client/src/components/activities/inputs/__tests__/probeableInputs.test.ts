/** Both probeable inputs: the client framing, and the ask-first reminder. */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import axios from 'axios'
import ProbeableCodeInput from '../ProbeableCodeInput.vue'
import ProbeableSpecInput from '../ProbeableSpecInput.vue'

vi.mock('axios')
vi.mock('@/features/editor/Editor.vue', () => ({
  default: { name: 'EditorStub', template: '<div />' },
}))

const MESSAGE =
  'You have not asked the client anything since your last attempt. Submit anyway?'

let wrapper: VueWrapper
afterEach(() => {
  wrapper.unmount()
  vi.clearAllMocks()
})

const dialog = () => document.querySelector<HTMLElement>('[role="alertdialog"]')
const button = (name: string) =>
  [...document.querySelectorAll<HTMLButtonElement>('[role="alertdialog"] button')]
    .find(b => b.textContent?.trim() === name) as HTMLButtonElement

describe.each([
  ['probeable_code', ProbeableCodeInput, 'Ask the Client, Then Write the Code'],
  ['probeable_spec', ProbeableSpecInput, 'Ask the Client, Then Write the Specification'],
])('%s', (_type, component, heading) => {
  async function setup(status: Record<string, unknown>) {
    const full = { mode: 'explore', remaining: null, used: 0, can_probe: true, message: '', ...status }
    vi.mocked(axios.get).mockResolvedValue({ data: full })
    wrapper = mount(component as typeof ProbeableCodeInput, {
      attachTo: document.body,
      props: {
        modelValue: 'def f(x):\n    return x',
        problem: {
          slug: 'ask-first',
          display_config: { section_label: 'Server English' },
          input_config: { label: 'Server English' },
          probe_config: { function_signature: 'def f(x: int) -> int', function_name: 'f' },
        } as never,
      },
    })
    await flushPromises()
    return wrapper.find('#submitButton')
  }

  it('uses the translated client framing, not the English of the API', async () => {
    await setup({})
    expect(wrapper.find('.section-label').text()).toBe(heading)
    expect(wrapper.find('.probe-btn').text()).toContain('Ask the client')
    expect(wrapper.text()).not.toContain('Server English')
    expect(wrapper.text()).not.toMatch(/probe|oracle|mystery|discover/i)
  })

  it('submits at once when no reminder is due', async () => {
    const submit = await setup({ reminder_due: false })
    await submit.trigger('click')
    expect(dialog()).toBeNull()
    expect(wrapper.emitted('submit')).toEqual([['not_shown']])
  })

  it('skips the reminder while no question is left, and shows it once one is back', async () => {
    vi.useFakeTimers()
    try {
      const submit = await setup({
        mode: 'timed', remaining: 0, max_probes: 1, refill_seconds: 60,
        seconds_to_next_probe: 60, can_probe: false, reminder_due: true,
      })
      await submit.trigger('click')
      expect(dialog()).toBeNull()
      expect(wrapper.emitted('submit')).toEqual([['not_shown']])

      await vi.advanceTimersByTimeAsync(60_000)
      await submit.trigger('click')
      expect(dialog()?.textContent).toContain(MESSAGE)
      expect(wrapper.emitted('submit')).toHaveLength(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('submits at once when the status never loaded', async () => {
    vi.mocked(axios.get).mockRejectedValue(new Error('offline'))
    const submit = await setup({})
    await submit.trigger('click')
    expect(wrapper.emitted('submit')).toEqual([['not_shown']])
  })

  it('asks once, and "Submit anyway" submits', async () => {
    const submit = await setup({ reminder_due: true })
    await submit.trigger('click')
    expect(dialog()?.textContent).toContain(MESSAGE)
    expect(wrapper.emitted('submit')).toBeUndefined()

    button('Submit anyway').click()
    await flushPromises()
    expect(wrapper.emitted('submit')).toEqual([['accepted']])
  })

  it('goes back on Escape, and reports it with the next submission', async () => {
    const submit = await setup({ reminder_due: true })
    await submit.trigger('click')
    dialog()?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(wrapper.emitted('submit')).toBeUndefined()

    // The student asks a question, so the reminder is no longer due
    vi.mocked(axios.post).mockResolvedValue({
      data: {
        success: true,
        result: 5,
        probe_status: { mode: 'explore', remaining: null, can_probe: true, reminder_due: false },
      },
    })
    const args = wrapper.find('#probe-args')
    args.element.textContent = '5'
    await args.trigger('input')
    await wrapper.find('.probe-btn').trigger('click')
    await flushPromises()
    await submit.trigger('click')
    expect(wrapper.emitted('submit')).toEqual([['declined']])
  })

  it.each([
    ['timed', { mode: 'timed', remaining: 0, max_probes: 1, refill_seconds: 60, seconds_to_next_probe: 60 }],
    ['cooldown', { mode: 'cooldown', remaining: 0, max_probes: 1, cooldown_attempts: 1, cooldown_refill: 1, submissions_to_next_refill: 1 }],
  ])('keeps Submit available with no questions left (%s)', async (_mode, status) => {
    const submit = await setup({ ...status, can_probe: false, reminder_due: true })
    expect(wrapper.find('.probe-btn').attributes('disabled')).toBeDefined()
    expect(submit.attributes('disabled')).toBeUndefined()
    await submit.trigger('click')
    expect(wrapper.emitted('submit')).toEqual([['not_shown']])
  })
})
