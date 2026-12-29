import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import DOMPurify from 'dompurify'
import i18n from '@/i18n'
import type { ActivityProblem } from '../../types'
import McqInput from '../McqInput.vue'

describe('McqInput: the question', () => {
  const html = (question_text: string) => {
    const wrapper = mount(McqInput, {
      global: { plugins: [i18n] },
      props: {
        modelValue: '',
        problem: { slug: 'mcq', question_text, input_config: { type: 'radio', options: [] } } as never,
      },
    })
    return wrapper.find('.question-text')
  }

  it('keeps line breaks and renders code fences', () => {
    const question = html('What is printed?\nLook closely.\n\n```python\nx = 1\nprint(x)\n```')
    expect(question.find('br').exists()).toBe(true)
    expect(question.find('pre code').text()).toBe('x = 1\nprint(x)')
    expect(question.text()).not.toContain('```')
  })

  it.each([
    'What does List<String> hold?',
    'In C: #include <stdio.h>',
    '<T> void f(Map<String, T> m) and 1 < 2 && 3 > 2',
    'Which tag is bold: <b>x</b> or <!-- x -->?',
  ])('shows angle brackets as they were written: %s', (text) => {
    expect(html(text).text()).toBe(text)
  })

  it('keeps line breaks after a line that starts with a type or a tag', () => {
    const question = html('<div>\nfirst\nsecond')
    expect(question.text()).toContain('<div>')
    expect(question.findAll('br')).toHaveLength(2)
  })

  it('goes only through DOMPurify', () => {
    // As in EmbedProblem.test.ts: happy-dom checks the wiring, not the sanitiser
    const sanitize = vi.spyOn(DOMPurify, 'sanitize').mockReturnValue('<p class="clean">ok</p>')
    const question = html('Hello <img src="x" onerror="alert(1)">')
    expect(sanitize).toHaveBeenCalledTimes(1)
    expect(question.html()).not.toContain('onerror')
    expect(question.find('.clean').text()).toBe('ok')
    sanitize.mockRestore()
  })
})

/**
 * The radio or checkbox itself is hidden, so students click its label. The
 * browser answers a label click with a second click, on the input.
 */
describe('McqInput: clicking the text of an option', () => {
  let wrapper: VueWrapper

  afterEach(() => wrapper.unmount())

  function render(type: 'radio' | 'checkbox') {
    wrapper = mount(McqInput, {
      attachTo: document.body,
      global: { plugins: [i18n] },
      props: {
        modelValue: '',
        'onUpdate:modelValue': (value: string) => wrapper.setProps({ modelValue: value }),
        problem: {
          slug: 'mcq',
          input_config: {
            type,
            options: [
              { id: 'a', text: 'Option a' },
              { id: 'b', text: 'Option b' },
            ],
          },
        } as unknown as ActivityProblem,
      },
    })
    return (index: number) => wrapper.findAll('.mcq-label')[index].trigger('click')
  }

  const canSubmit = () => wrapper.find('.submit-button').attributes('disabled') === undefined

  it('selects and unselects options of a multiple-answer problem', async () => {
    const click = render('checkbox')
    await click(0)
    await click(1)
    expect(wrapper.props('modelValue')).toBe('["a","b"]')
    expect(canSubmit()).toBe(true)
    await click(0)
    expect(wrapper.props('modelValue')).toBe('["b"]')
  })

  it('selects one option of a single-answer problem', async () => {
    const click = render('radio')
    await click(0)
    await click(1)
    expect(wrapper.props('modelValue')).toBe('b')
    expect(canSubmit()).toBe(true)
  })
})
