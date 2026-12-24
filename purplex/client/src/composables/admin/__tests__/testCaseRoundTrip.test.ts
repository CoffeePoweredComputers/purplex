/**
 * Loading a problem in the editor and saving it unchanged must send its test
 * cases as they are stored: the server replaces the stored ones with them, so a
 * field missing from the payload is lost (#322).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import axios from 'axios'
import { withSetup } from '../../../test/setup'
import { LANGUAGE_METADATA } from '../../../test/languageMetadata'
import type { ContentApiService } from '../../../services/contentService'
import type { ProblemDetailed, TestCaseDisplay } from '../../../types'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../useProgrammingLanguages'
import { useProblemEditor } from '../useProblemEditor'

vi.mock('axios', () => ({
  default: { get: vi.fn(), put: vi.fn() },
}))

const TYPES = ['eipl', 'prompt', 'debug_fix', 'probeable_code', 'probeable_spec']
const LANGUAGES = ['python', 'java', 'c']

const STORED: TestCaseDisplay[] = [
  { id: 11, inputs: [1, 'a "b"\n'], expected_output: [1, 2], description: 'plain', is_hidden: false, is_sample: false, order: 0 },
  { id: 12, inputs: [-2, ''], expected_output: [], description: 'hidden', is_hidden: true, is_sample: false, order: 1 },
  { id: 13, inputs: [0, '5'], expected_output: [0], description: 'sample', is_hidden: false, is_sample: true, order: 2 },
  { id: 14, inputs: [7, 'True'], expected_output: [7], description: '', is_hidden: true, is_sample: true, order: 3 },
]
// The row's id is not sent: the server creates the rows anew.
const EXPECTED = STORED.map(({ id: _id, ...fields }) => fields)

function storedProblem(problemType: string, language: string): ProblemDetailed {
  return {
    slug: 'p',
    title: 'P',
    description: 'd',
    difficulty: 'beginner',
    problem_type: problemType,
    programming_language: language,
    function_name: 'f',
    function_signature: 'def f(n: int, s: str) -> list[int]',
    reference_solution: 'code',
    tags: [],
    categories: [],
    test_cases: STORED,
  } as unknown as ProblemDetailed
}

describe('test cases of a problem saved unchanged', () => {
  beforeEach(async () => {
    resetProgrammingLanguagesCache()
    vi.mocked(axios.get).mockResolvedValue({ data: LANGUAGE_METADATA })
    await loadProgrammingLanguages()
  })

  afterEach(() => {
    vi.mocked(axios.put).mockReset()
    resetProgrammingLanguagesCache()
  })

  describe.each(TYPES)('%s', (problemType) => {
    it.each(LANGUAGES)('are sent as stored, twice in a row (%s)', async (language) => {
      const problem = storedProblem(problemType, language)
      const updateProblem = vi.fn().mockResolvedValue(problem)
      const editor = withSetup(() => useProblemEditor({
        api: {
          getProblem: vi.fn().mockResolvedValue(problem),
          getProblemHints: vi.fn().mockResolvedValue([]),
          updateHints: vi.fn().mockResolvedValue(undefined),
          updateProblem,
        } as unknown as ContentApiService,
      }))

      await editor.loadProblem('p')
      await editor.saveProblem()
      await editor.saveProblem()

      expect(updateProblem).toHaveBeenCalledTimes(2)
      expect(updateProblem.mock.calls[0][1].test_cases).toEqual(EXPECTED)
      expect(updateProblem.mock.calls[1][1].test_cases).toEqual(EXPECTED)
    })

    it.each(LANGUAGES)('are sent as stored without an injected API (%s)', async (language) => {
      const problem = storedProblem(problemType, language)
      vi.mocked(axios.get).mockImplementation(url => Promise.resolve({
        data: String(url).includes('hints') ? { hints: [] } : problem,
      }))
      vi.mocked(axios.put).mockResolvedValue({ data: problem })
      const editor = withSetup(() => useProblemEditor())

      await editor.loadProblem('p')
      await editor.saveProblem()

      const saved = vi.mocked(axios.put).mock.calls.find(([url]) => !url.includes('hints'))
      expect((saved?.[1] as ProblemDetailed).test_cases).toEqual(EXPECTED)
    })
  })

  it('sends a new test case as a plain one', () => {
    const editor = withSetup(() => useProblemEditor())
    editor.testCases.addTestCase(1)
    expect(editor.testCases.convertForBackend()).toMatchObject([
      { is_hidden: false, is_sample: false },
    ])
  })
})
