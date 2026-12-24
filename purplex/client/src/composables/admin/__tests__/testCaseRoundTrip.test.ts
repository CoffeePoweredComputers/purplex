/**
 * Loading a problem in the editor and saving it unchanged must send its test
 * cases as they are stored: with every field (#322) and with their id, by which
 * the server finds the stored one (#327). Each value the author did not edit is
 * also named as kept, so that the server keeps its own: JavaScript cannot send
 * back 2.0 or an integer above 2^53 (#328).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import axios from 'axios'
import { nextTick } from 'vue'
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

/** What a save sends for test cases the author did not touch */
const unchanged = (tests: TestCaseDisplay[]) => tests.map(tc => ({
  ...tc,
  kept_inputs: tc.inputs.map((_, i) => i),
  kept_expected_output: true,
}))

function storedProblem(
  problemType: string,
  language: string,
  fields: object = {},
): ProblemDetailed {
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
    ...fields,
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
      expect(updateProblem.mock.calls[0][1].test_cases).toEqual(unchanged(STORED))
      expect(updateProblem.mock.calls[1][1].test_cases).toEqual(unchanged(STORED))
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
      expect((saved?.[1] as ProblemDetailed).test_cases).toEqual(unchanged(STORED))
    })
  })

  describe('values that the text of a field cannot tell', () => {
    // None and an int for a str; an int that the JSON of 9007199254740993 becomes
    const ODD: TestCaseDisplay[] = [
      { id: 21, inputs: [2, null], expected_output: [9007199254740992], description: ' padded ', is_hidden: false, is_sample: false, order: 4 },
      { id: 22, inputs: [3, 5], expected_output: null, description: '', is_hidden: false, is_sample: false, order: 9 },
    ]

    async function open(fields: object = {}) {
      const problem = storedProblem('debug_fix', 'python', { test_cases: ODD, ...fields })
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
      return { editor, sent: () => updateProblem.mock.lastCall?.[1] }
    }

    it('are sent as stored', async () => {
      const { editor, sent } = await open()
      await editor.saveProblem()
      expect(sent().test_cases).toEqual(unchanged(ODD))
    })

    it('are read from the field once the author edits it, the others are kept', async () => {
      const { editor, sent } = await open()
      const [first, second] = editor.testCases.testCases.value
      editor.testCases.updateParameterValue(first, 1, 'None')
      editor.testCases.updateExpected(second, '[2]')

      await editor.saveProblem()

      const [stored, other] = unchanged(ODD)
      expect(sent().test_cases).toEqual([
        { ...stored, inputs: [2, 'None'], kept_inputs: [0] },
        { ...other, expected_output: [2], kept_expected_output: false },
      ])
    })

    it('are read again when the declared type changes', async () => {
      const { editor, sent } = await open()
      editor.form.updateField('function_signature', 'def f(n: str, s: str) -> list[int]')
      await nextTick()

      await editor.saveProblem()

      const [first] = sent().test_cases
      expect(first.inputs).toEqual(['2', null])
      expect(first.kept_inputs).toEqual([1])
      expect(first.kept_expected_output).toBe(true)
    })

    it('sends code with its final newline', async () => {
      const { editor, sent } = await open({
        reference_solution: 'def f(n, s):\n    return [n]\n',
        buggy_code: 'def f(n, s):\n    return []\n',
      })
      await editor.saveProblem()
      expect(sent().reference_solution).toBe('def f(n, s):\n    return [n]\n')
      expect(sent().buggy_code).toBe('def f(n, s):\n    return []\n')
    })
  })

  it('leaves the stored counterexample of a Refute problem alone', async () => {
    const problem = storedProblem('refute', 'java', {
      claim_text: 'f is never negative',
      claim_predicate: 'result >= 0',
      question_text: 'Disprove it',
      expected_counterexample: { n: -1, s: '' },
    })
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

    const sent = updateProblem.mock.calls[0][1]
    expect(sent.claim_text).toBe('f is never negative')
    expect(sent).not.toHaveProperty('expected_counterexample')
    expect(sent).not.toHaveProperty('question_text')
  })

  it('sends a new test case as a plain one', () => {
    const editor = withSetup(() => useProblemEditor())
    editor.testCases.addTestCase(1)
    expect(editor.testCases.convertForBackend()).toMatchObject([
      { is_hidden: false, is_sample: false },
    ])
  })
})
