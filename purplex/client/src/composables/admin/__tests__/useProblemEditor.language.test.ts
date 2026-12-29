import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import axios from 'axios'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../useProgrammingLanguages'
import type { ContentApiService } from '../../../services/contentService'
import { LANGUAGE_METADATA } from '../../../test/languageMetadata'
import { withSetup } from '../../../test/setup'
import type { ProblemDetailed } from '../../../types'
import { useProblemEditor } from '../useProblemEditor'

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}))

function makeEditor(api?: Partial<ContentApiService>) {
  return withSetup(() => useProblemEditor(api ? { api: api as ContentApiService } : undefined))
}

function problem(overrides: Partial<ProblemDetailed>): ProblemDetailed {
  return {
    slug: 'p',
    title: 'P',
    description: '',
    difficulty: 'beginner',
    problem_type: 'debug_fix',
    function_name: 'f',
    function_signature: '',
    reference_solution: '',
    tags: [],
    categories: [],
    test_cases: [],
    ...overrides,
  } as unknown as ProblemDetailed
}

beforeEach(async () => {
  resetProgrammingLanguagesCache()
  vi.mocked(axios.get).mockResolvedValue({ data: LANGUAGE_METADATA })
  await loadProgrammingLanguages()
})

afterEach(() => {
  resetProgrammingLanguagesCache()
})

describe('useProblemEditor: saving and testing by language', () => {
  function apiReturning(saved: ProblemDetailed) {
    return {
      createProblem: vi.fn().mockResolvedValue(saved),
      updateProblem: vi.fn().mockResolvedValue(saved),
      testProblem: vi.fn().mockResolvedValue({ results: [] }),
      updateHints: vi.fn().mockResolvedValue({}),
    }
  }

  it('does not send a language for a new Python problem', async () => {
    const api = apiReturning(problem({ programming_language: 'python' }))
    const editor = makeEditor(api)
    editor.form.setForm({ title: 'T', function_signature: 'def f(x: int) -> int:', reference_solution: 'def f(x):\n    return x' })
    await editor.saveProblem()
    const payload = api.createProblem.mock.calls[0][0]
    expect(payload).not.toHaveProperty('programming_language')
    expect(payload.function_name).toBe('f')

    await editor.runCode()
    const testPayload = api.testProblem.mock.calls[0][0]
    expect(testPayload).not.toHaveProperty('programming_language')
    expect(testPayload).not.toHaveProperty('function_signature')
  })

  it('sends the language, the signature\'s name and the signature for Java', async () => {
    const api = apiReturning(problem({ programming_language: 'java' }))
    const editor = makeEditor(api)
    editor.form.setForm({
      title: 'T',
      problem_type: 'debug_fix',
      function_signature: 'def isEven(n: int) -> bool:',
      reference_solution: 'public static boolean isEven(int n) { return n % 2 == 0; }',
    })
    editor.setProgrammingLanguage('java')
    await editor.runCode()
    expect(api.testProblem.mock.calls[0][0]).toMatchObject({
      programming_language: 'java',
      function_signature: 'def isEven(n: int) -> bool:',
      function_name: 'isEven',
    })

    await editor.saveProblem()
    const payload = api.createProblem.mock.calls[0][0]
    expect(payload.programming_language).toBe('java')
    expect(payload.function_name).toBe('isEven')
  })

  it('sends Python when a loaded Java problem is switched back', async () => {
    const api = {
      ...apiReturning(problem({ programming_language: 'python' })),
      getProblem: vi.fn().mockResolvedValue(problem({ programming_language: 'java' })),
      getProblemHints: vi.fn().mockResolvedValue([]),
    }
    const editor = makeEditor(api)
    await editor.loadProblem('p')
    editor.setProgrammingLanguage('python')
    await editor.saveProblem()
    expect(api.updateProblem.mock.calls[0][1].programming_language).toBe('python')
  })

  it('puts server errors next to the selector and the test cases', async () => {
    const error = {
      error: 'programming_language: cannot change',
      status: 400,
      details: {
        programming_language: ['The programming language cannot be changed because this problem has 2 student submission(s).'],
        test_cases: ['Test 1, expected output: expected a bool'],
      },
    }
    const api = { ...apiReturning(problem({})), createProblem: vi.fn().mockRejectedValue(error) }
    const editor = makeEditor(api)
    editor.form.setForm({ title: 'T', function_signature: 'def f(x: int) -> bool:', reference_solution: 'x' })
    editor.setProgrammingLanguage('java')
    editor.testCases.addTestCase(1)
    await expect(editor.saveProblem()).rejects.toBe(error)
    expect(editor.languageError.value).toContain('2 student submission(s)')
    expect(editor.testCases.getServerErrors(0)).toEqual(['Test 1, expected output: expected a bool'])

    editor.setProgrammingLanguage('python')
    expect(editor.languageError.value).toBeNull()
  })
})
