import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import i18n from '@/i18n'
import type { ActivityProblem } from '../../types'
import McqInput from '../McqInput.vue'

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
