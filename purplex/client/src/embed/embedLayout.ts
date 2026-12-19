/**
 * Options a host puts in the embed address (/embed/<public_id>/?...).
 *
 * - `height`: the frame height in px the embed asks the host for, once, with
 *   `lti.frameResize` (DEFAULT_FRAME_HEIGHT when absent or out of bounds).
 *   The embed lays itself out in whatever height the frame really has.
 * - `theme`: `light` or `dark`; otherwise the visitor's system setting.
 *   embed.html applies the same rule before first paint.
 */
import type { EffectiveTheme } from '@/composables/useTheme'

export const DEFAULT_FRAME_HEIGHT = 560
export const MIN_FRAME_HEIGHT = 320
export const MAX_FRAME_HEIGHT = 2000

/** Below this frame width the two panes become two tabs. */
export const NARROW_FRAME_QUERY = '(max-width: 699px)'

export function frameHeightFromSearch(search: string): number {
  const raw = new URLSearchParams(search).get('height')
  if (raw === null || !/^\d+$/.test(raw)) {
    return DEFAULT_FRAME_HEIGHT
  }
  const height = Number(raw)
  return height >= MIN_FRAME_HEIGHT && height <= MAX_FRAME_HEIGHT ? height : DEFAULT_FRAME_HEIGHT
}

/** The `theme` the host asked for, or null to follow the system. */
export function themeFromSearch(search: string): EffectiveTheme | null {
  const raw = new URLSearchParams(search).get('theme')
  return raw === 'light' || raw === 'dark' ? raw : null
}
