import { afterEach, describe, expect, it, vi } from 'vitest'
import axios from 'axios'
import {
  languageOptionsForProblemType,
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../test/languageMetadata'
import type { ProgrammingLanguagesResponse } from '../../types'

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}))

/** Metadata as served with only Python enabled (before the release switch). */
const PYTHON_ONLY: ProgrammingLanguagesResponse = {
  languages: [LANGUAGE_METADATA.languages[0]],
  problem_types: { eipl: ['python'], debug_fix: ['python'], refute: ['python'] },
  default: 'python',
}

async function serve(metadata: ProgrammingLanguagesResponse): Promise<void> {
  resetProgrammingLanguagesCache()
  vi.mocked(axios.get).mockResolvedValue({ data: metadata })
  await loadProgrammingLanguages()
}

function keys(problemType: string, current?: string | null): string[] {
  return languageOptionsForProblemType(problemType, current).map(option => option.key)
}

describe('languageOptionsForProblemType', () => {
  afterEach(() => {
    resetProgrammingLanguagesCache()
    vi.mocked(axios.get).mockReset()
  })

  it('offers the enabled languages a type supports, with their labels', async () => {
    await serve(LANGUAGE_METADATA)
    expect(languageOptionsForProblemType('debug_fix')).toEqual([
      { key: 'python', label: 'Python' },
      { key: 'java', label: 'Java' },
      { key: 'c', label: 'C' },
    ])
    expect(keys('eipl', null)).toEqual(['python', 'java', 'c'])
  })

  it('offers only Python for Python-only types', async () => {
    await serve(LANGUAGE_METADATA)
    expect(keys('refute')).toEqual(['python'])
    expect(keys('refute', 'python')).toEqual(['python'])
  })

  it('offers only Python when no other language is enabled', async () => {
    await serve(PYTHON_ONLY)
    expect(keys('debug_fix')).toEqual(['python'])
    expect(keys('eipl', null)).toEqual(['python'])
  })

  it('keeps a problem\'s language that the server no longer lists', async () => {
    await serve(PYTHON_ONLY)
    expect(languageOptionsForProblemType('debug_fix', 'java')).toEqual([
      { key: 'python', label: 'Python' },
      { key: 'java', label: 'java' },
    ])
  })

  it('offers only Python before the metadata has loaded', () => {
    resetProgrammingLanguagesCache()
    expect(keys('debug_fix')).toEqual(['python'])
  })
})
