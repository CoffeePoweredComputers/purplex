/**
 * Ask for a taller frame while an element's content does not fit in it.
 *
 * The pane fills the frame's height and scrolls when its content is taller.
 * Whatever is hidden that way is asked for on top of the frame's height, again
 * whenever the content grows (a probe history getting longer). The content's
 * height must not depend on the frame's, or every answer would ask for more.
 */
import { onBeforeUnmount, onMounted, onUpdated, type Ref } from 'vue'

export function useFrameGrowth(
  pane: Ref<HTMLElement | null>,
  request: (height: number) => void
): void {
  let observer: ResizeObserver | null = null
  const observed = new WeakSet<Element>()

  function measure(): void {
    const hidden = pane.value ? pane.value.scrollHeight - pane.value.clientHeight : 0
    if (hidden > 0) {
      request(window.innerHeight + hidden)
    }
  }

  /** The pane keeps its size when its content grows: watch the content. */
  function observe(): void {
    if (!observer || !pane.value) {
      return
    }
    for (const element of [pane.value, ...pane.value.children]) {
      if (!observed.has(element)) {
        observed.add(element)
        observer.observe(element)
      }
    }
  }

  onMounted(() => {
    if (typeof ResizeObserver === 'undefined') {
      return
    }
    observer = new ResizeObserver(measure)
    observe()
  })
  onUpdated(observe)
  onBeforeUnmount(() => observer?.disconnect())
}
