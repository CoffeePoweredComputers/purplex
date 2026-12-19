import { afterEach, describe, expect, it, vi } from 'vitest'
import { readPreference, savePreference } from '../preferenceStorage'

// Node 25+ ships its own localStorage global that shadows happy-dom's, so
// the storage is stubbed (as in useTheme.test.ts).
function memoryStorage() {
  const items = new Map<string, string>()
  return {
    getItem: vi.fn((key: string) => items.get(key) ?? null),
    setItem: vi.fn((key: string, value: string) => {
      items.set(key, value)
    }),
  }
}

describe('preferenceStorage', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('reads back a saved preference', () => {
    vi.stubGlobal('localStorage', memoryStorage())
    savePreference('modal-size', 'large')
    expect(readPreference('modal-size')).toBe('large')
    expect(readPreference('missing')).toBeNull()
  })

  it('does not throw when storage is blocked (third-party iframe)', () => {
    const blocked = () => {
      throw new DOMException('The operation is insecure.', 'SecurityError')
    }
    vi.stubGlobal('localStorage', { getItem: blocked, setItem: blocked })

    expect(() => savePreference('modal-size', 'large')).not.toThrow()
    expect(readPreference('modal-size')).toBeNull()
  })
})
