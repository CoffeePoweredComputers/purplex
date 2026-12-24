import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ConfirmDialog from '../ConfirmDialog.vue'

let wrapper: VueWrapper
afterEach(() => {
  wrapper.unmount()
  document.body.innerHTML = ''
})

const dialog = () => document.querySelector('[role="alertdialog"]') as HTMLElement

async function open() {
  wrapper = mount(ConfirmDialog, {
    attachTo: document.body,
    props: { visible: false, title: 'Title', message: 'Message' },
  })
  await wrapper.setProps({ visible: true })
  await flushPromises()
}

describe('ConfirmDialog', () => {
  it('is described by its message', async () => {
    await open()
    const id = dialog().getAttribute('aria-describedby') as string
    expect(document.getElementById(id)?.textContent?.trim()).toBe('Message')
    expect(dialog().getAttribute('aria-modal')).toBe('true')
  })

  it('cancels on Escape', async () => {
    await open()
    dialog().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    expect(wrapper.emitted('cancel')).toHaveLength(1)
    expect(wrapper.emitted('confirm')).toBeUndefined()
  })
})
