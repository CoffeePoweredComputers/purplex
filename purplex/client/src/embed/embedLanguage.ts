/**
 * Interface language of the embed page (`?lang=` on the embed address).
 *
 * - `lang` one of EMBED_LOCALES: that language.
 * - Anything else, or absent: the first of the browser's languages that is
 *   one of EMBED_LOCALES (by primary subtag, so `es-MX` gives `es`), else
 *   English.
 *
 * embed.html applies the same rule to `<html lang>` before first paint (a
 * unit test keeps the two in step). Nothing is stored: the embed never reads
 * or writes the app's saved language.
 *
 * Adding a language: add its code here (and to the list in embed.html and
 * EMBED_LANGUAGES in purplex/embed/services/session_service.py) and give it
 * a folder in src/i18n/locales/ with an index.ts and an embed.json.
 */
import type { SupportedLocale } from '@/i18n'
import { log } from '@/utils/logger'

export const EMBED_LOCALES = ['en', 'es', 'hi', 'te', 'zh', 'mi'] as const

export type EmbedLocale = (typeof EMBED_LOCALES)[number] & SupportedLocale

export const DEFAULT_EMBED_LOCALE: EmbedLocale = 'en'

export function isEmbedLocale(value: unknown): value is EmbedLocale {
  return typeof value === 'string' && (EMBED_LOCALES as readonly string[]).includes(value)
}

/** The embed's language for address query `search` and the browser's languages. */
export function embedLocaleFromSearch(
  search: string,
  browserLanguages: readonly string[] = []
): EmbedLocale {
  const requested = new URLSearchParams(search).get('lang')
  if (isEmbedLocale(requested)) {
    return requested
  }
  for (const language of browserLanguages) {
    const primary = String(language || '').split('-')[0].toLowerCase()
    if (isEmbedLocale(primary)) {
      return primary
    }
  }
  return DEFAULT_EMBED_LOCALE
}

/** The browser's preferred languages, most preferred first. */
export function browserLanguages(nav: Pick<Navigator, 'languages' | 'language'> = navigator): string[] {
  if (nav.languages && nav.languages.length > 0) {
    return [...nav.languages]
  }
  return nav.language ? [nav.language] : []
}

type MessageModule = { default: Record<string, unknown> }

// One lazy chunk per locale file; nothing but English is in the first chunk.
const LOCALE_INDEXES = import.meta.glob<MessageModule>('../i18n/locales/*/index.ts')
const LOCALE_EMBED = import.meta.glob<MessageModule>('../i18n/locales/*/embed.json')

/**
 * The messages of `locale` (its index plus its embed.json), or null when the
 * locale has no folder. English is bundled with the page and never loaded.
 */
export async function loadEmbedMessages(
  locale: EmbedLocale
): Promise<Record<string, unknown> | null> {
  const index = LOCALE_INDEXES[`../i18n/locales/${locale}/index.ts`]
  const embed = LOCALE_EMBED[`../i18n/locales/${locale}/embed.json`]
  if (!index || !embed) {
    return null
  }
  const [main, embedOnly] = await Promise.all([index(), embed()])
  return { ...main.default, ...embedOnly.default }
}

/** What applyEmbedLocale changes (the i18n instance's global composer). */
export interface EmbedLocaleTarget {
  setLocaleMessage: (locale: EmbedLocale, messages: Record<string, unknown>) => void
  locale: { value: string }
}

/**
 * Load `locale`'s messages into `target`, make it the active locale and set
 * `<html lang>`. Falls back to English (and says so in `<html lang>`) when
 * the messages cannot be loaded. Returns the locale in use.
 */
export async function applyEmbedLocale(
  target: EmbedLocaleTarget,
  locale: EmbedLocale,
  load: typeof loadEmbedMessages = loadEmbedMessages,
  root: Pick<HTMLElement, 'setAttribute'> = document.documentElement
): Promise<EmbedLocale> {
  let active: EmbedLocale = DEFAULT_EMBED_LOCALE
  if (locale !== DEFAULT_EMBED_LOCALE) {
    try {
      const messages = await load(locale)
      if (messages) {
        target.setLocaleMessage(locale, messages)
        active = locale
      } else {
        log.warn(`Embed locale "${locale}" has no messages, using English`)
      }
    } catch (error) {
      log.warn(`Embed locale "${locale}" failed to load, using English`, error)
    }
  }
  target.locale.value = active
  root.setAttribute('lang', active)
  return active
}
