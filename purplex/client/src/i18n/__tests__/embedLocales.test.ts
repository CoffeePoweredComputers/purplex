/**
 * Every language the embed offers (EMBED_LOCALES) has every string the embed
 * can show, with the same placeholders as English.
 *
 * The embed's string set is not a hand-kept list: it is traced from the
 * embed's entry (src/embed-main.ts) through every module it imports, static
 * or lazy, and every key-shaped string literal in those modules that names an
 * English message (or, as `prefix.${...}`, a group of them) is in the set.
 * A component the embed starts to use, or a key a component starts to use,
 * joins the set by itself.
 */
import { existsSync, readFileSync, statSync } from 'fs'
import { dirname, join, resolve } from 'path'
import { describe, expect, it } from 'vitest'
import { EMBED_LOCALES } from '@/embed/embedLanguage'

const SRC = resolve(__dirname, '../..')
const LOCALES = join(SRC, 'i18n', 'locales')
const NAMESPACES = ['common', 'auth', 'feedback', 'problems', 'admin', 'embed']

function flatten(obj: Record<string, unknown>, prefix = '', out = new Map<string, string>()) {
  for (const [key, value] of Object.entries(obj)) {
    const path = prefix ? `${prefix}.${key}` : key
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      flatten(value as Record<string, unknown>, path, out)
    } else {
      out.set(path, String(value))
    }
  }
  return out
}

/** All messages of a locale folder, by dotted key. */
function localeMessages(code: string): Map<string, string> {
  const messages = new Map<string, string>()
  for (const ns of NAMESPACES) {
    const file = join(LOCALES, code, `${ns}.json`)
    if (existsSync(file)) {
      for (const [key, value] of flatten(JSON.parse(readFileSync(file, 'utf-8')))) {
        messages.set(key, value)
      }
    }
  }
  return messages
}

function resolveImport(from: string, spec: string): string | null {
  let base: string
  if (spec.startsWith('@/')) {
    base = join(SRC, spec.slice(2))
  } else if (spec.startsWith('.')) {
    base = resolve(dirname(from), spec)
  } else {
    return null
  }
  for (const ext of ['', '.ts', '.vue', '.js', '/index.ts', '/index.js']) {
    const path = base + ext
    if (existsSync(path) && statSync(path).isFile()) {
      return path
    }
  }
  return null
}

/** Source modules the embed page loads, from its entry, static and lazy imports. */
function embedModules(): string[] {
  const seen = new Set<string>()
  const pending = [join(SRC, 'embed-main.ts')]
  while (pending.length > 0) {
    const file = pending.pop() as string
    if (seen.has(file)) {
      continue
    }
    seen.add(file)
    const code = readFileSync(file, 'utf-8')
    for (const match of code.matchAll(/(?:from\s+|import\s*\(\s*|import\s+)['"]([^'"]+)['"]/g)) {
      const target = resolveImport(file, match[1])
      if (target && /\.(ts|vue|js)$/.test(target) && !target.includes('/i18n/locales/')) {
        pending.push(target)
      }
    }
  }
  return [...seen]
}

/** The message keys the embed page can show. */
function embedKeys(english: Map<string, string>): Set<string> {
  const keys = [...english.keys()]
  const used = new Set<string>()
  for (const file of embedModules()) {
    const code = readFileSync(file, 'utf-8')
    for (const match of code.matchAll(/(?<=['"`])([A-Za-z_]\w*(?:\.\w+)+)(?=['"`])/g)) {
      const literal = match[1]
      if (english.has(literal)) {
        used.add(literal)
      } else {
        keys.filter((key) => key.startsWith(`${literal}.`)).forEach((key) => used.add(key))
      }
    }
    for (const match of code.matchAll(/`([A-Za-z_]\w*(?:\.\w+)*\.)\$\{/g)) {
      keys.filter((key) => key.startsWith(match[1])).forEach((key) => used.add(key))
    }
  }
  return used
}

function placeholders(value: string): string[] {
  return (value.match(/\{[^}]*\}/g) ?? []).sort()
}

const english = localeMessages('en')
const EMBED_KEYS = embedKeys(english)

describe('embed string set', () => {
  it('is traced from the embed entry (sanity check of the tracer)', () => {
    // Keys of the notice, an input, a feedback component and the hint menu.
    for (const key of [
      'embed.notice.start',
      'problems.eipl.sectionLabel',
      'feedback.correctnessModal.title',
      'problems.hintButton.hintTypes.variable_fade',
      'problems.probe.invalidType.dict',
    ]) {
      expect(EMBED_KEYS.has(key), key).toBe(true)
    }
    // The main app's own screens are not part of it.
    expect([...EMBED_KEYS].some((key) => key.startsWith('admin.'))).toBe(false)
    expect(EMBED_KEYS.size).toBeGreaterThan(250)
  })
})

describe.each(EMBED_LOCALES.filter((code) => code !== 'en'))('embed locale %s', (code) => {
  const messages = localeMessages(code)

  it('has an index.ts and an embed.json', () => {
    expect(existsSync(join(LOCALES, code, 'index.ts'))).toBe(true)
    expect(existsSync(join(LOCALES, code, 'embed.json'))).toBe(true)
  })

  it('has every string the embed can show', () => {
    const missing = [...EMBED_KEYS].filter((key) => !messages.get(key))
    expect(missing, `Missing in ${code}: ${missing.join(', ')}`).toEqual([])
  })

  it('translates the Refute Test button', () => {
    const key = 'problems.refute.test'
    expect(messages.get(key)).not.toBe(english.get(key))
  })

  it('has no key English does not have', () => {
    const extra = [...messages.keys()].filter((key) => !english.has(key))
    expect(extra).toEqual([])
  })

  it('keeps the English placeholders', () => {
    const mismatched = [...EMBED_KEYS]
      .filter((key) => messages.has(key))
      .filter(
        (key) =>
          JSON.stringify(placeholders(messages.get(key) as string)) !==
          JSON.stringify(placeholders(english.get(key) as string))
      )
    expect(mismatched).toEqual([])
  })

  it('has no bare @ (it breaks vue-i18n rendering, issue #120)', () => {
    const bare = [...messages.entries()]
      .filter(([, value]) => /@/.test(value.replace(/\{'@'\}/g, '')))
      .map(([key]) => key)
    expect(bare).toEqual([])
  })
})
