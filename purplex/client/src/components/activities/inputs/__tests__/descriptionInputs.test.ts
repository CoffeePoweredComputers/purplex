/** Inputs for a written answer: the heading, and how long the answer must be. */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import axios from 'axios'
import EiplInput from '../EiplInput.vue'
import PromptInput from '../PromptInput.vue'
import ProbeableSpecInput from '../ProbeableSpecInput.vue'

vi.mock('axios')
vi.mock('@/features/editor/Editor.vue', () => ({
  default: { name: 'EditorStub', template: '<div />' },
}))

let wrapper: VueWrapper
afterEach(() => wrapper.unmount())

async function render(component: unknown, props: Record<string, unknown>, problem = {}) {
  vi.mocked(axios.get).mockResolvedValue({ data: {} })
  wrapper = mount(component as typeof EiplInput, {
    props: { modelValue: '', problem: { slug: 'p', ...problem } as never, ...props },
  })
  await flushPromises()
}

describe.each([
  ['eipl', EiplInput],
  ['prompt', PromptInput],
  ['probeable_spec', ProbeableSpecInput],
])('%s: a too short answer', (_type, component) => {
  const NOTE = 'Enter at least 12 characters to submit'
  const problem = { input_config: { min_length: 12, max_length: 20 } }

  it('says how long it must be until it is long enough', async () => {
    await render(component, { modelValue: '  too short  ' }, problem)
    expect(wrapper.find('.min-length-note').text()).toBe(NOTE)
    expect(wrapper.find('#submitButton').attributes('disabled')).toBeDefined()
    expect(wrapper.find('#submitButton').attributes('aria-label')).toBe(NOTE)

    await wrapper.setProps({ modelValue: 'long enough.' })
    expect(wrapper.find('.min-length-note').exists()).toBe(false)
    expect(wrapper.find('#submitButton').attributes('disabled')).toBeUndefined()
  })

  it('says nothing while an answer is being graded', async () => {
    await render(component, { disabled: true }, problem)
    expect(wrapper.find('.min-length-note').exists()).toBe(false)
  })
})

describe('prompt: the heading fits what is shown', () => {
  it.each([
    ['an image', { show_image: true }, 'Describe the image here'],
    ['a terminal', { show_terminal: true }, 'Describe what the program does'],
    ['a table of calls', { show_function_table: true }, 'Describe what the function does'],
  ])('%s', async (_name, display_config, heading) => {
    await render(PromptInput, {}, { display_config })
    expect(wrapper.find('.section-label').text()).toBe(heading)
  })
})
