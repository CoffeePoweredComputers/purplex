import { readFileSync } from 'fs'
import { resolve } from 'path'
import { describe, expect, it, vi } from 'vitest'
import {
  applyEmbedLocale,
  browserLanguages,
  EMBED_LOCALES,
  embedLocaleFromSearch,
  loadEmbedMessages,
} from '../embedLanguage'

describe('embedLocaleFromSearch', () => {
  it.each([
    ['?lang=es', [], 'es'],
    ['?lang=hi', ['en-US'], 'hi'],
    ['?lang=te', [], 'te'],
    ['?lang=zh', [], 'zh'],
    ['?lang=mi', ['es'], 'mi'],
    ['?lang=en', ['es-ES'], 'en'],
    ['?theme=dark&lang=es&height=600', [], 'es'],
    // Not one of the codes: the browser decides, else English.
    ['?lang=fr', ['es-MX', 'en'], 'es'],
    ['?lang=ES', [], 'en'],
    ['?lang=es-MX', [], 'en'],
    ['?lang=', ['zh-CN'], 'zh'],
    ['', ['fr-FR', 'mi-NZ', 'en'], 'mi'],
    ['', ['TE-in'], 'te'],
    ['', ['fr', 'de'], 'en'],
    ['', [], 'en'],
  ])('%s with browser %j gives %s', (search, browser, expected) => {
    expect(embedLocaleFromSearch(search, browser)).toBe(expected)
  })
})

describe('browserLanguages', () => {
  it('prefers navigator.languages and falls back to navigator.language', () => {
    expect(browserLanguages({ languages: ['es-ES', 'en'], language: 'es-ES' })).toEqual(['es-ES', 'en'])
    expect(browserLanguages({ languages: [], language: 'hi' })).toEqual(['hi'])
    expect(browserLanguages({ languages: [], language: '' })).toEqual([])
  })
})

describe('loadEmbedMessages', () => {
  it.each(EMBED_LOCALES.filter((code) => code !== 'en'))(
    'loads %s with its embed strings',
    async (code) => {
      const messages = (await loadEmbedMessages(code)) as { embed?: { notice?: { start?: string } } }
      expect(messages).not.toBeNull()
      expect(typeof messages.embed?.notice?.start).toBe('string')
    }
  )
})

describe('applyEmbedLocale', () => {
  function target() {
    return { setLocaleMessage: vi.fn(), locale: { value: 'en' } }
  }

  it('loads the locale, makes it active and sets <html lang>', async () => {
    const t = target()
    const root = { setAttribute: vi.fn() }
    const load = vi.fn().mockResolvedValue({ embed: { loading: 'Cargando' } })
    await expect(applyEmbedLocale(t, 'es', load, root)).resolves.toBe('es')
    expect(load).toHaveBeenCalledWith('es')
    expect(t.setLocaleMessage).toHaveBeenCalledWith('es', { embed: { loading: 'Cargando' } })
    expect(t.locale.value).toBe('es')
    expect(root.setAttribute).toHaveBeenCalledWith('lang', 'es')
  })

  it('loads nothing for English', async () => {
    const t = target()
    const root = { setAttribute: vi.fn() }
    const load = vi.fn()
    await expect(applyEmbedLocale(t, 'en', load, root)).resolves.toBe('en')
    expect(load).not.toHaveBeenCalled()
    expect(root.setAttribute).toHaveBeenCalledWith('lang', 'en')
  })

  it.each([
    ['a failed load', () => Promise.reject(new Error('chunk failed'))],
    ['no messages', () => Promise.resolve(null)],
  ])('stays in English on %s', async (_name, loader) => {
    const t = target()
    const root = { setAttribute: vi.fn() }
    await expect(applyEmbedLocale(t, 'hi', loader, root)).resolves.toBe('en')
    expect(t.setLocaleMessage).not.toHaveBeenCalled()
    expect(t.locale.value).toBe('en')
    expect(root.setAttribute).toHaveBeenCalledWith('lang', 'en')
  })
})

// The inline script in embed.html sets <html lang> before first paint; it
// must pick the language embed-main.ts then applies, and know the same codes.
describe('embed.html lang script', () => {
  const html = readFileSync(resolve(__dirname, '../../../embed.html'), 'utf-8')
  const inline = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1])

  function run(search: string, nav: { languages?: string[]; language?: string }): string | null {
    let lang: string | null = null
    const documentStub = {
      documentElement: {
        setAttribute: (name: string, value: string) => {
          if (name === 'lang') {
            lang = value
          }
        },
      },
    }
    const matchMedia = () => ({ matches: false })
    new Function('location', 'matchMedia', 'document', 'navigator', inline[0])(
      { search },
      matchMedia,
      documentStub,
      nav
    )
    return lang
  }

  it('lists the same codes as EMBED_LOCALES and never reads saved settings', () => {
    const listed = /var c=\[([^\]]*)\]/.exec(inline[0])?.[1]
    expect(listed?.split(',').map((code) => code.replace(/'/g, ''))).toEqual([...EMBED_LOCALES])
    expect(inline[0]).not.toContain('localStorage')
    expect(inline[0]).not.toContain('purplex_locale')
  })

  it.each([
    ['?lang=es', ['en-US']],
    ['?lang=mi', []],
    ['?lang=zh', ['hi']],
    ['?lang=fr', ['te-IN', 'en']],
    ['?lang=ES', ['de']],
    ['', ['zh-CN']],
    ['', ['fr-FR', 'es']],
    ['', ['fr']],
    ['', []],
  ])('agrees with embedLocaleFromSearch for %s and browser %j', (search, languages) => {
    expect(run(search, { languages, language: languages[0] ?? '' })).toBe(
      embedLocaleFromSearch(search, languages)
    )
  })

  it('falls back to navigator.language when navigator.languages is missing', () => {
    expect(run('', { language: 'hi-IN' })).toBe('hi')
  })
})
