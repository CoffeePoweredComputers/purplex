/** What the authoring panel says about each step, without a panel. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import axios from 'axios'
import { nextTick } from 'vue'
import { respond, stored, TYPES } from '../../../components/admin/authoring/__tests__/panel'
import type { AuthoringDeclaration } from '../../../components/admin/authoring/types'
import type { ContentApiService } from '../../../services/contentService'
import { withSetup } from '../../../test/setup'
import { differingLines } from '../../../utils/lineDiff'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../useProgrammingLanguages'
import { stepsOf } from '../authoringRules'
import { useAuthoringState } from '../useAuthoringState'
import { usePaneLayout } from '../usePaneLayout'
import { useProblemEditor } from '../useProblemEditor'

vi.mock('axios', () => ({ default: { get: vi.fn(), put: vi.fn() } }))

beforeEach(async () => {
  resetProgrammingLanguagesCache()
  vi.mocked(axios.get).mockImplementation(respond)
  await loadProgrammingLanguages()
})

afterEach(resetProgrammingLanguagesCache)

async function load(type: 'eipl' | 'debug_fix', fields: object = {}) {
  const api = {
    getProblem: vi.fn().mockResolvedValue(stored(type, fields)),
    getProblemHints: vi.fn().mockResolvedValue([]),
  }
  const editor = withSetup(() => useProblemEditor({ api: api as unknown as ContentApiService }))
  await editor.loadActivityTypes()
  await editor.loadProblem('p')
  const state = withSetup(() => useAuthoringState(
    editor, editor.declaration as Parameters<typeof useAuthoringState>[1],
  ))
  const stateOf = (name: string) => state.steps.value.find(step => step.name === name)
  return { api, editor, state, stateOf }
}

describe('steps', () => {
  it('are the declared tabs with the function second', () => {
    const [eipl, debugFix] = TYPES.map(({ authoring }) =>
      stepsOf(authoring as AuthoringDeclaration).map(step => step.name))
    expect(eipl).toEqual(['basics', 'function', 'tests', 'hints', 'levels'])
    expect(debugFix).toEqual(['basics', 'function', 'tests', 'bug'])
  })

  it('a wrong value counts before a missing one, and both before a change upstream', async () => {
    const { editor, stateOf } = await load('eipl')
    expect(stateOf('tests')?.state).toBe('ok')
    editor.form.updateField('function_signature', 'def evens(nums: list[int], k: int, m: int) -> int:')
    editor.testCases.insertInput(2)
    await nextTick()
    expect(stateOf('tests')).toMatchObject({ state: 'todo', status: '2 things missing' })
    const [row] = editor.testCases.testCases.value
    editor.testCases.updateParameterValue(row, 2, 'x')
    await nextTick()
    expect(stateOf('tests')).toMatchObject({ state: 'error', status: '1 problem' })
  })

  it('a step is out of date when what it builds on changes, until it is edited or confirmed', async () => {
    const { editor, state, stateOf } = await load('debug_fix')
    editor.form.updateReferenceSolution('def evens(nums, k):\n    return 9\n')
    await nextTick()
    expect(stateOf('tests')).toMatchObject({ state: 'stale', status: 'Check: Reference' })
    expect(stateOf('bug')?.state).toBe('stale')

    editor.testCases.updateExpected(editor.testCases.testCases.value[0], '9')
    await nextTick()
    expect(stateOf('tests')?.state).toBe('ok')

    state.openStep('bug')
    expect(state.staleNeeds.value).toEqual(['reference', 'tests'])
    state.confirmStillRight()
    expect(stateOf('bug')?.state).toBe('ok')
  })

  it('values written another way are the same values', async () => {
    const { editor, stateOf } = await load('debug_fix')
    editor.testCases.updateParameterValue(editor.testCases.testCases.value[0], 0, '[1,   2]')
    await nextTick()
    expect(stateOf('bug')?.state).toBe('ok')
  })

  it('an empty step is not out of date', async () => {
    const { editor, stateOf } = await load('eipl')
    editor.form.updateReferenceSolution('def evens(nums: list[int], k: int) -> int:\n    return 9\n')
    await nextTick()
    expect(stateOf('hints')).toMatchObject({ state: 'ok', status: 'Optional, nothing on' })
    expect(stateOf('levels')?.state).toBe('ok')
  })
})

describe('what blocks a save', () => {
  it('nothing in a stored problem that the old editors saved', async () => {
    const { state } = await load('debug_fix', {
      function_signature: 'def f(a, b: Optional[int]) -> Whatever:',
      bug_hints: [{ level: 1, text: '' }],
      test_cases: [{ id: 1, inputs: [1.5], expected_output: 'x', description: '', order: 0 }],
    })
    expect(state.blockingIssues.value).toEqual([])
  })

  it('a stored signature without a type once the author edits it', async () => {
    const { editor, state } = await load('eipl', { function_signature: 'def f(a) -> int:', test_cases: [
      { id: 1, inputs: [1], expected_output: 1, description: '', order: 0 },
    ] })
    expect(state.blockingIssues.value).toEqual([])
    editor.form.updateField('function_signature', 'def g(a) -> int:')
    expect(state.blockingIssues.value.map(issue => issue.focusId)).toEqual(['signature_param_0'])
  })
})

describe('hints of a type without a hints tab', () => {
  it('are neither loaded nor counted', async () => {
    const { api } = await load('debug_fix')
    expect(api.getProblemHints).not.toHaveBeenCalled()
  })
})

describe('usePaneLayout', () => {
  it('leaves room for the tabs', () => {
    const pane = usePaneLayout()
    pane.resize(5000, 1366)
    expect(pane.width.value).toBe(886)
    pane.resize(10, 1366)
    expect(pane.width.value).toBe(320)
  })
})

describe('differingLines', () => {
  it.each([
    ['a\nb\nc', 'a\nx\nc', [2], [2]],
    ['a\nb\nc', 'a\nc', [2], []],
    ['a\nc', 'a\nb\nc\n', [], [2]],
    ['a', 'a', [], []],
  ])('%j and %j', (left, right, onlyLeft, onlyRight) => {
    expect(differingLines(left, right)).toEqual({ left: onlyLeft, right: onlyRight })
  })
})
