import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, ref } from 'vue'
import { useFrameGrowth } from '../useFrameGrowth'

function setup(scrollHeight: number, clientHeight: number) {
  const observed: Element[] = []
  let resized: () => void = () => {}
  const disconnect = vi.fn()
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        resized = callback
      }
      observe(element: Element) {
        observed.push(element)
      }
      disconnect = disconnect
    }
  )
  const request = vi.fn()
  const wrapper = mount(
    defineComponent({
      setup() {
        const pane = ref<HTMLElement | null>(null)
        useFrameGrowth(pane, request)
        return () => h('div', { ref: pane }, [h('p'), h('p')])
      },
    })
  )
  Object.defineProperty(wrapper.element, 'scrollHeight', { value: scrollHeight })
  Object.defineProperty(wrapper.element, 'clientHeight', { value: clientHeight })
  return { wrapper, request, observed, disconnect, resize: () => resized() }
}

afterEach(() => vi.unstubAllGlobals())

describe('useFrameGrowth', () => {
  it('asks for the height that is hidden, on top of the frame', () => {
    const { request, resize, observed } = setup(680, 580)
    resize()
    expect(request).toHaveBeenCalledWith(window.innerHeight + 100)
    // The pane and its content: the pane itself does not resize when that grows.
    expect(observed).toHaveLength(3)
  })

  it('asks for nothing when everything fits, and stops on unmount', () => {
    const { wrapper, request, resize, disconnect } = setup(580, 580)
    resize()
    expect(request).not.toHaveBeenCalled()
    wrapper.unmount()
    expect(disconnect).toHaveBeenCalled()
  })
})
