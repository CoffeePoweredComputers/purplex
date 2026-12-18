/**
 * Bundled Ace modes for the programming languages the platform supports.
 *
 * Every mode is a module in this bundle, imported explicitly. Ace never
 * fetches one itself: some authoring screens point Ace's basePath at an old
 * CDN copy, so a mode Ace had to fetch would come from there. Until a mode's
 * module has run, callers use 'text' (built into Ace), then switch.
 *
 * Python's mode is imported statically by the editor and the Python
 * tokenizer, so it is ready from the start. Java and C are loaded on first
 * use, so Python-only pages do not pay for them.
 */

// The mode modules register themselves on the global `ace` this sets up.
import 'ace-builds'

const MODE_LOADERS: Record<string, () => Promise<unknown>> = {
  python: () => import('ace-builds/src-noconflict/mode-python'),
  java: () => import('ace-builds/src-noconflict/mode-java'),
  c_cpp: () => import('ace-builds/src-noconflict/mode-c_cpp'),
}

const ready = new Set<string>(['text', 'python'])
const loading = new Map<string, Promise<boolean>>()

/** Whether Ace can use `mode` right now without fetching anything. */
export function isAceModeReady(mode: string): boolean {
  return ready.has(mode)
}

/**
 * Load the bundled module for `mode`. Resolves true once Ace can use the
 * mode, false when it is not bundled (callers then keep 'text').
 */
export function ensureAceMode(mode: string): Promise<boolean> {
  if (ready.has(mode)) {
    return Promise.resolve(true)
  }
  const loader = MODE_LOADERS[mode]
  if (!loader) {
    return Promise.resolve(false)
  }
  let promise = loading.get(mode)
  if (!promise) {
    promise = loader()
      .then(() => {
        ready.add(mode)
        return true
      })
      .catch(() => {
        loading.delete(mode)
        return false
      })
    loading.set(mode, promise)
  }
  return promise
}
