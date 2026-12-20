import { readFileSync } from 'fs'
import { resolve } from 'path'
import { describe, expect, it } from 'vitest'
import {
  DEFAULT_FRAME_HEIGHT,
  frameHeightFromSearch,
  MAX_FRAME_HEIGHT,
  MIN_FRAME_HEIGHT,
  themeFromSearch,
} from '../embedLayout'

describe('frameHeightFromSearch', () => {
  it.each([
    ['', DEFAULT_FRAME_HEIGHT],
    ['?height=700', 700],
    [`?height=${MIN_FRAME_HEIGHT}`, MIN_FRAME_HEIGHT],
    [`?height=${MAX_FRAME_HEIGHT}`, MAX_FRAME_HEIGHT],
    [`?height=${MIN_FRAME_HEIGHT - 1}`, DEFAULT_FRAME_HEIGHT],
    [`?height=${MAX_FRAME_HEIGHT + 1}`, DEFAULT_FRAME_HEIGHT],
    ['?height=600px', DEFAULT_FRAME_HEIGHT],
    ['?height=-600', DEFAULT_FRAME_HEIGHT],
    ['?height=6e2', DEFAULT_FRAME_HEIGHT],
    ['?height=', DEFAULT_FRAME_HEIGHT],
    ['?theme=light&height=480', 480],
  ])('%s gives %i', (search, expected) => {
    expect(frameHeightFromSearch(search)).toBe(expected)
  })
})

describe('themeFromSearch', () => {
  it.each([
    ['?theme=light', 'light'],
    ['?theme=dark', 'dark'],
    ['?height=500&theme=dark', 'dark'],
    ['', null],
    ['?theme=auto', null],
    ['?theme=LIGHT', null],
    ['?theme=sepia', null],
  ])('%s gives %s', (search, expected) => {
    expect(themeFromSearch(search)).toBe(expected)
  })
})

// The inline script in embed.html sets data-theme before first paint; it must
// pick the theme embed-main.ts then applies (setPageTheme), or the page
// flashes the other theme.
describe('embed.html theme script', () => {
  const html = readFileSync(resolve(__dirname, '../../../embed.html'), 'utf-8')
  const inline = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1])

  function run(search: string, systemLight: boolean): string | null {
    let attribute: string | null = null
    const documentStub = {
      documentElement: {
        setAttribute: (name: string, value: string) => {
          if (name === 'data-theme') {
            attribute = value
          }
        },
      },
    }
    const matchMedia = (query: string) => ({
      matches: /prefers-color-scheme:\s*light/.test(query) ? systemLight : !systemLight,
    })
    new Function('location', 'matchMedia', 'document', 'navigator', inline[0])(
      { search },
      matchMedia,
      documentStub,
      { languages: ['en-US'], language: 'en-US' }
    )
    return attribute
  }

  it('is a single inline script that does not read the app’s saved theme', () => {
    expect(inline).toHaveLength(1)
    expect(inline[0]).not.toContain('localStorage')
  })

  it.each([
    ['', true],
    ['', false],
    ['?theme=light', false],
    ['?theme=dark', true],
    ['?theme=auto', true],
    ['?theme=bogus', false],
  ])('agrees with themeFromSearch for %s and system light=%s', (search, systemLight) => {
    const expected = themeFromSearch(search) ?? (systemLight ? 'light' : 'dark')
    expect(run(search, systemLight)).toBe(expected)
  })
})
