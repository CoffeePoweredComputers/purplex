/**
 * Saved view preferences (modal size, wrapper theme) in localStorage.
 *
 * Storage can throw: a browser that blocks third-party storage throws on
 * every access from the embed iframe (Firefox with third-party cookies
 * blocked, Safari). A preference then lasts for the page only.
 */

export function readPreference(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

export function savePreference(key: string, value: string): void {
  try {
    localStorage.setItem(key, value)
  } catch {
    // Storage unavailable: the caller keeps the value in memory.
  }
}
