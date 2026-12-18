import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { computed } from 'vue'
import axios from 'axios'
import {
  aceModeFor,
  commentLine,
  commentPrefixFor,
  getLanguageInfo,
  languagesForProblemType,
  loadProgrammingLanguages,
  PROGRAMMING_LANGUAGES_URL,
  resetProgrammingLanguagesCache,
  supportsSuggestedTrace,
  useProgrammingLanguages,
} from '../useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../test/languageMetadata'

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}))

vi.mock('@/utils/logger', () => ({
  log: { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() },
}))

const mockGet = vi.mocked(axios.get)

describe('useProgrammingLanguages', () => {
  beforeEach(() => {
    resetProgrammingLanguagesCache()
    mockGet.mockReset()
  })

  afterEach(() => {
    resetProgrammingLanguagesCache()
  })

  describe('before the metadata loads', () => {
    it('still resolves the default language (Python) as before', () => {
      expect(getLanguageInfo(null)?.key).toBe('python')
      expect(aceModeFor(undefined)).toBe('python')
      expect(aceModeFor('python')).toBe('python')
      expect(commentPrefixFor(null)).toBe('#')
      expect(commentLine(null, 'No code available')).toBe('# No code available')
      expect(supportsSuggestedTrace(undefined)).toBe(true)
      expect(languagesForProblemType('eipl')).toEqual(['python'])
    })

    it('treats other languages as unknown: plain text, no trace', () => {
      expect(getLanguageInfo('java')).toBeNull()
      expect(aceModeFor('java')).toBe('text')
      expect(commentPrefixFor('java')).toBe('')
      expect(commentLine('java', 'No code available')).toBe('No code available')
      expect(supportsSuggestedTrace('java')).toBe(false)
    })
  })

  describe('loading', () => {
    it('fetches the endpoint once and shares the result', async () => {
      mockGet.mockResolvedValue({ data: LANGUAGE_METADATA })

      const [a, b] = await Promise.all([loadProgrammingLanguages(), loadProgrammingLanguages()])
      await loadProgrammingLanguages()

      expect(mockGet).toHaveBeenCalledTimes(1)
      expect(mockGet).toHaveBeenCalledWith(PROGRAMMING_LANGUAGES_URL)
      expect(a).toEqual(LANGUAGE_METADATA)
      expect(b).toBe(a)
    })

    it('resolves to null and retries next time when the request fails', async () => {
      mockGet.mockRejectedValueOnce(new Error('offline'))
      expect(await loadProgrammingLanguages()).toBeNull()
      expect(aceModeFor('python')).toBe('python')

      mockGet.mockResolvedValueOnce({ data: LANGUAGE_METADATA })
      expect(await loadProgrammingLanguages()).toEqual(LANGUAGE_METADATA)
      expect(mockGet).toHaveBeenCalledTimes(2)
    })

    it('rejects a response that is not language metadata', async () => {
      mockGet.mockResolvedValueOnce({ data: { results: [] } })
      expect(await loadProgrammingLanguages()).toBeNull()
      expect(getLanguageInfo('java')).toBeNull()
    })

    it('survives an axios mock that returns nothing', async () => {
      mockGet.mockReturnValueOnce(undefined as never)
      expect(await loadProgrammingLanguages()).toBeNull()
    })
  })

  describe('after the metadata loads', () => {
    beforeEach(async () => {
      mockGet.mockResolvedValue({ data: LANGUAGE_METADATA })
      await loadProgrammingLanguages()
    })

    it('maps each language to its Ace mode', () => {
      expect(aceModeFor('python')).toBe('python')
      expect(aceModeFor('java')).toBe('java')
      expect(aceModeFor('c')).toBe('c_cpp')
      expect(aceModeFor(null)).toBe('python')
      expect(aceModeFor('cobol')).toBe('text')
    })

    it('gives each language its comment prefix', () => {
      expect(commentPrefixFor('python')).toBe('#')
      expect(commentPrefixFor('java')).toBe('//')
      expect(commentPrefixFor('c')).toBe('//')
      expect(commentLine('java', 'No code submitted')).toBe('// No code submitted')
      expect(commentLine(undefined, 'No code submitted')).toBe('# No code submitted')
    })

    it('reads the Suggested Trace flag', () => {
      expect(supportsSuggestedTrace('python')).toBe(true)
      expect(supportsSuggestedTrace(null)).toBe(true)
      expect(supportsSuggestedTrace('java')).toBe(false)
      expect(supportsSuggestedTrace('c')).toBe(false)
    })

    it('lists the languages each problem type supports', () => {
      expect(languagesForProblemType('debug_fix')).toEqual(['python', 'java', 'c'])
      expect(languagesForProblemType('refute')).toEqual(['python'])
      expect(languagesForProblemType('unknown')).toEqual([])
    })
  })

  it('the composable is reactive: computeds update when the metadata arrives', async () => {
    let resolve!: (value: unknown) => void
    mockGet.mockReturnValueOnce(new Promise(r => { resolve = r }) as never)

    const languages = useProgrammingLanguages()
    const javaMode = computed(() => languages.aceModeFor('java'))

    expect(languages.isLoaded.value).toBe(false)
    expect(javaMode.value).toBe('text')

    resolve({ data: LANGUAGE_METADATA })
    await flushPromises()

    expect(languages.isLoaded.value).toBe(true)
    expect(languages.languages.value.map(l => l.key)).toEqual(['python', 'java', 'c'])
    expect(javaMode.value).toBe('java')
  })
})
