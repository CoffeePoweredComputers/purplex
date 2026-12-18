/**
 * useProgrammingLanguages - programming language metadata from the server.
 *
 * GET /api/programming-languages/ serves each enabled language's label, Ace
 * mode, comment prefix and feature flags, and which problem types support
 * which languages. It is fetched once per page load and shared by every
 * caller; the client keeps no per-language table of its own.
 *
 * Until the metadata arrives (or if the request fails), the default language
 * (Python) still resolves, so Python problems behave exactly as before. A
 * language the server does not list resolves to null: callers fall back to
 * plain text and hide language-specific features.
 */

import axios from 'axios'
import { computed, type ComputedRef, ref } from 'vue'
import type {
  ProgrammingLanguage,
  ProgrammingLanguageInfo,
  ProgrammingLanguagesResponse,
} from '../types'
import { log } from '../utils/logger'

export const PROGRAMMING_LANGUAGES_URL = '/api/programming-languages/'

/** Default language key, used when a problem or submission names none. */
export const DEFAULT_PROGRAMMING_LANGUAGE: ProgrammingLanguage = 'python'

/**
 * The default language as the server describes it, used only before the
 * metadata has loaded or when the request fails. It keeps Python problems
 * working exactly as they did before languages existed.
 */
const DEFAULT_LANGUAGE_FALLBACK: ProgrammingLanguageInfo = {
  key: DEFAULT_PROGRAMMING_LANGUAGE,
  label: 'Python',
  ace_mode: 'python',
  comment_prefix: '#',
  signature_types: [],
  features: { suggested_trace: true },
}

const metadata = ref<ProgrammingLanguagesResponse | null>(null)
let pending: Promise<ProgrammingLanguagesResponse | null> | null = null

/**
 * Fetch the metadata once; later calls share the same request or result.
 * A failed request is logged and retried on the next call.
 */
export function loadProgrammingLanguages(): Promise<ProgrammingLanguagesResponse | null> {
  if (metadata.value) {
    return Promise.resolve(metadata.value)
  }
  if (!pending) {
    pending = Promise.resolve()
      .then(() => axios.get<ProgrammingLanguagesResponse>(PROGRAMMING_LANGUAGES_URL))
      .then(response => {
        const data = response?.data
        if (!data || !Array.isArray(data.languages) || typeof data.problem_types !== 'object') {
          throw new Error('Unexpected programming language metadata shape')
        }
        metadata.value = data
        return data
      })
      .catch((error: unknown) => {
        log.warn('Failed to load programming language metadata', error)
        pending = null
        return null
      })
  }
  return pending
}

/** Forget the cached metadata (tests only). */
export function resetProgrammingLanguagesCache(): void {
  metadata.value = null
  pending = null
}

/** Normalize a possibly missing key to a registry key. */
export function resolveLanguageKey(key?: string | null): ProgrammingLanguage {
  return key || metadata.value?.default || DEFAULT_PROGRAMMING_LANGUAGE
}

/**
 * Metadata for a language, or null when the server does not list it.
 * A missing key means the default language.
 */
export function getLanguageInfo(key?: string | null): ProgrammingLanguageInfo | null {
  const resolved = resolveLanguageKey(key)
  const found = metadata.value?.languages.find(language => language.key === resolved)
  if (found) {
    return found
  }
  return resolved === DEFAULT_PROGRAMMING_LANGUAGE ? DEFAULT_LANGUAGE_FALLBACK : null
}

/** Ace mode name for a language; 'text' when the language is unknown. */
export function aceModeFor(key?: string | null): string {
  return getLanguageInfo(key)?.ace_mode ?? 'text'
}

/** Line-comment prefix for a language; '' when the language is unknown. */
export function commentPrefixFor(key?: string | null): string {
  return getLanguageInfo(key)?.comment_prefix ?? ''
}

/** `text` as a line comment in the language (plain text when unknown). */
export function commentLine(key: string | null | undefined, text: string): string {
  const prefix = commentPrefixFor(key)
  return prefix ? `${prefix} ${text}` : text
}

/** Whether the Suggested Trace hint (Python Tutor) applies to a language. */
export function supportsSuggestedTrace(key?: string | null): boolean {
  return getLanguageInfo(key)?.features.suggested_trace ?? false
}

/**
 * Language keys a problem type supports. Before the metadata loads, only
 * the default language is known.
 */
export function languagesForProblemType(problemType: string): ProgrammingLanguage[] {
  if (!metadata.value) {
    return [DEFAULT_PROGRAMMING_LANGUAGE]
  }
  return metadata.value.problem_types[problemType] ?? []
}

/** One choice in the authoring language selector. */
export interface LanguageOption {
  key: ProgrammingLanguage
  label: string
}

/**
 * Languages an instructor may choose for a problem of `problemType`: the
 * enabled languages its handler supports, in server order. A problem's
 * `current` language is kept as an option even when the server no longer
 * lists it (disabled after the problem was written), so the selector can
 * still show it.
 */
export function languageOptionsForProblemType(
  problemType: string,
  current?: string | null,
): LanguageOption[] {
  const options: LanguageOption[] = languagesForProblemType(problemType).map(key => ({
    key,
    label: getLanguageInfo(key)?.label ?? key,
  }))
  const resolved = resolveLanguageKey(current)
  if (!options.some(option => option.key === resolved)) {
    options.push({ key: resolved, label: getLanguageInfo(resolved)?.label ?? resolved })
  }
  return options
}

export interface UseProgrammingLanguagesReturn {
  /** Enabled languages, in server order (empty until loaded) */
  languages: ComputedRef<ProgrammingLanguageInfo[]>
  /** Whether the metadata has loaded */
  isLoaded: ComputedRef<boolean>
  load: typeof loadProgrammingLanguages
  getLanguageInfo: typeof getLanguageInfo
  aceModeFor: typeof aceModeFor
  commentPrefixFor: typeof commentPrefixFor
  commentLine: typeof commentLine
  supportsSuggestedTrace: typeof supportsSuggestedTrace
  languagesForProblemType: typeof languagesForProblemType
  languageOptionsForProblemType: typeof languageOptionsForProblemType
}

/**
 * Reactive access to the language metadata. Starts the (shared) fetch on
 * first use; the helpers are reactive, so computeds that call them update
 * when the metadata arrives.
 */
export function useProgrammingLanguages(): UseProgrammingLanguagesReturn {
  void loadProgrammingLanguages()
  return {
    languages: computed(() => metadata.value?.languages ?? []),
    isLoaded: computed(() => metadata.value !== null),
    load: loadProgrammingLanguages,
    getLanguageInfo,
    aceModeFor,
    commentPrefixFor,
    commentLine,
    supportsSuggestedTrace,
    languagesForProblemType,
    languageOptionsForProblemType,
  }
}
