/**
 * Every message of every locale compiles.
 *
 * A message vue-i18n cannot compile (a bare @, an unclosed brace) throws while
 * a component renders and leaves that component blank (issue #120). Messages
 * compile only when first shown, so nothing else catches one before a user.
 *
 * Locales and namespaces are found on disk, so a new one is covered by itself.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createI18n } from 'vue-i18n'

const FILES = import.meta.glob<Record<string, unknown>>('../locales/*/*.json', {
  eager: true,
  import: 'default',
})

/** All string messages of a locale file, as [dotted key, message]. */
function flatten(value: unknown, path = ''): [string, string][] {
  if (typeof value === 'string') {
    return [[path, value]]
  }
  return Object.entries(value ?? {}).flatMap(([key, child]) =>
    flatten(child, path ? `${path}.${key}` : key)
  )
}

/** One line per message that does not compile. */
function compileErrors(messages: [string, string][]): string[] {
  // Indexed by position, so a key is never parsed as a path.
  const i18n = createI18n({
    legacy: false,
    locale: 'en',
    messages: { en: Object.fromEntries(messages.map(([, message], i) => [`m${i}`, message])) },
  })
  return messages.flatMap(([key, message], i) => {
    try {
      i18n.global.t(`m${i}`)
      return []
    } catch (error) {
      return [`${key}: ${(error as Error).message} in ${JSON.stringify(message)}`]
    }
  })
}

describe('i18n message compilation', () => {
  // Outside production vue-i18n only logs a compile error and shows the raw
  // message; in production it throws, which is what users get.
  beforeEach(() => {
    vi.stubEnv('NODE_ENV', 'production')
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it.each([
    ['a bare @', 'you@example.com'],
    ['an unclosed brace', 'Hello {name'],
    ['an empty placeholder', 'Hello {}'],
  ])('detects %s (sanity check of the detector)', (_name, message) => {
    expect(compileErrors([['valid', "you{'@'}example.com"], ['broken', message]])).toEqual([
      expect.stringMatching(/^broken: /),
    ])
  })

  it('finds the locale files', () => {
    expect(Object.keys(FILES)).toEqual(
      expect.arrayContaining(['../locales/en/auth.json', '../locales/es/auth.json'])
    )
  })

  it.each(Object.keys(FILES))('%s compiles', (file) => {
    const messages = flatten(FILES[file])
    expect(messages.length).toBeGreaterThan(0)
    expect(compileErrors(messages)).toEqual([])
  })
})
