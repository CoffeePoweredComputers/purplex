import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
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
  props: { problemSlug: { type: String, required: true }, currentAttempts: { type: Number, default: 0 } },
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
})
