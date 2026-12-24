import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { h } from 'vue'
import EmbedCodePanel from '../EmbedCodePanel.vue'

const CODE = 'def total(nums):\n    acc = 0\n    for n in nums:\n        acc += n\n    return acc'

/** Shows the code it is given, like the read-only editor. */
const EditorStub = {
  name: 'Editor',
  props: { value: { type: String, default: '' } },
  render(this: { value: string }) {
    return h('pre', { class: 'editor-stub' }, this.value)
  },
}

/** Opens and toggles Variable Fade, as the real hint menu does. */
const HintButtonStub = {
  name: 'HintButton',
  props: { problemSlug: { type: String, required: true }, currentAttempts: { type: Number, default: 0 }, activeHintTypes: { type: Array, default: () => [] } },
  emits: ['hint-used', 'hint-toggled', 'remove-all-hints'],
  render(this: {
    problemSlug: string
    currentAttempts: number
    $emit: (event: string, ...args: unknown[]) => void
  }) {
    const content = { mappings: [{ from: 'acc', to: 'running_sum' }] }
    return h('div', { class: 'hint-stub', 'data-slug': this.problemSlug, 'data-attempts': String(this.currentAttempts) }, [
      h('button', {
        class: 'use',
        onClick: () => this.$emit('hint-used', { problemSlug: this.problemSlug, hintType: 'variable_fade' }),
      }),
      h('button', {
        class: 'on',
        onClick: () => this.$emit('hint-toggled', { hintType: 'variable_fade', isActive: true, hintData: { content } }),
      }),
      h('button', {
        class: 'on-malformed',
        onClick: () => this.$emit('hint-toggled', { hintType: 'variable_fade', isActive: true, hintData: { content: {} } }),
      }),
      h('button', { class: 'clear', onClick: () => this.$emit('remove-all-hints') }),
    ])
  },
}

function mountPanel(language?: string) {
  return mount(EmbedCodePanel, {
    props: {
      problem: { slug: 'sum-it', title: 'Sum it', problem_type: 'eipl', reference_solution: CODE, programming_language: language } as never,
      attempts: 2,
    },
    global: {
      stubs: { Editor: EditorStub, HintButton: HintButtonStub, SuggestedTraceOverlay: true, PyTutorModal: true },
    },
  })
}

describe('EmbedCodePanel', () => {
  afterEach(() => {
    delete window.$notify
  })

  it('shows the code and offers the hints of the embed problem', () => {
    const wrapper = mountPanel()
    expect(wrapper.find('.editor-stub').text()).toBe(CODE)
    expect(wrapper.find('.hint-stub').attributes('data-slug')).toBe('sum-it')
    expect(wrapper.find('.hint-stub').attributes('data-attempts')).toBe('2')
  })

  it('reports a hint the visitor opened', async () => {
    const wrapper = mountPanel()
    await wrapper.find('.use').trigger('click')
    expect(wrapper.emitted('hint-used')).toEqual([['variable_fade']])
  })

  it('applies a toggled hint to the code and removes it again', async () => {
    const wrapper = mountPanel()
    await wrapper.find('.on').trigger('click')
    await flushPromises()
    expect(wrapper.find('.editor-stub').text()).toContain('running_sum = 0')
    expect(wrapper.find('.editor-stub').text()).not.toContain('acc')

    await wrapper.find('.clear').trigger('click')
    await flushPromises()
    expect(wrapper.find('.editor-stub').text()).toBe(CODE)
  })
  it('tells the hint menu which hints are on', async () => {
    const wrapper = mountPanel()
    const menu = wrapper.findComponent(HintButtonStub)
    expect(menu.props('activeHintTypes')).toEqual([])

    await wrapper.find('.on').trigger('click')
    await flushPromises()
    expect(menu.props('activeHintTypes')).toEqual(['variable_fade'])
  })

  it('tells the visitor when a hint cannot be applied, and leaves the code as it was', async () => {
    window.$notify = vi.fn()
    const wrapper = mountPanel()
    await wrapper.find('.on-malformed').trigger('click')
    await flushPromises()

    expect(window.$notify).toHaveBeenCalledTimes(1)
    expect(window.$notify).toHaveBeenCalledWith(expect.objectContaining({
      type: 'error',
      message: 'Hint not applied',
      details: 'This hint could not be shown in the code. Please try again.',
    }))
    expect(wrapper.findComponent(HintButtonStub).props('activeHintTypes')).toEqual([])
    expect(wrapper.find('.editor-stub').text()).toBe(CODE)
  })
})
