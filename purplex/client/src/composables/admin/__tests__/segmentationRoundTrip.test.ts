/**
 * Comprehension levels of the types that are graded on them: the editor shows
 * what the server grades on (#323), and saving a problem unchanged sends the
 * stored fields back as they are (#328).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { withSetup } from '../../../test/setup'
import type { ContentApiService } from '../../../services/contentService'
import type { ProblemDetailed } from '../../../types'
import { useProblemEditor } from '../useProblemEditor'

const EXAMPLES = {
  relational: { prompt: 'squares x', segments: ['squares'], code_lines: [[2]] },
  multi_structural: { prompt: 'takes x', segments: ['takes x', 'returns'], code_lines: [[1], [2]] },
}

const LEVELS = ['segmentation_config', 'segmentation_threshold', 'requires_highlevel_comprehension'] as const

/** name, stored fields, and whether the server grades on them */
const STORED = [
  ['an empty config, on by the type default', {
    segmentation_config: {}, segmentation_threshold: 2, requires_highlevel_comprehension: true,
  }, true],
  ['an empty config, not required', {
    segmentation_config: {}, segmentation_threshold: 2, requires_highlevel_comprehension: false,
  }, false],
  ['examples and a setting the editor does not show', {
    segmentation_config: { enabled: true, examples: EXAMPLES, feedback_messages: { relational: 'Good' } },
    segmentation_threshold: 5,
    requires_highlevel_comprehension: true,
  }, true],
  ['examples while off', {
    segmentation_config: { enabled: false, examples: EXAMPLES },
    segmentation_threshold: 4,
    requires_highlevel_comprehension: true,
  }, false],
] as const

describe.each(['eipl', 'probeable_spec'])('comprehension levels of %s', (problemType) => {
  let updateProblem: ReturnType<typeof vi.fn>

  async function open(fields: object, enabled: boolean) {
    const problem = {
      slug: 'p',
      title: 'P',
      problem_type: problemType,
      function_signature: 'def f(x: int) -> int',
      reference_solution: 'code',
      test_cases: [],
      segmentation_enabled: enabled,
      ...fields,
    } as unknown as ProblemDetailed
    updateProblem = vi.fn().mockResolvedValue(problem)
    const editor = withSetup(() => useProblemEditor({
      api: {
        getProblem: vi.fn().mockResolvedValue(problem),
        getProblemHints: vi.fn().mockResolvedValue([]),
        updateHints: vi.fn().mockResolvedValue(undefined),
        updateProblem,
      } as unknown as ContentApiService,
    }))
    await editor.loadProblem('p')
    return editor
  }

  function sent(call = 0): Record<string, unknown> {
    const payload = updateProblem.mock.calls[call][1]
    return Object.fromEntries(LEVELS.map(field => [field, payload[field]]))
  }

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it.each(STORED)('shows and keeps %s', async (_name, fields, enabled) => {
    const editor = await open(fields, enabled)
    expect(editor.segmentation.isEnabled.value).toBe(enabled)
    expect(editor.segmentation.threshold.value).toBe(fields.segmentation_threshold)

    await editor.saveProblem()
    await editor.saveProblem()

    expect(sent(0)).toEqual(fields)
    expect(sent(1)).toEqual(fields)
  })

  it('sends what the author changes, and keeps the settings not shown', async () => {
    const editor = await open(STORED[2][1], true)
    editor.segmentation.setThreshold(1)
    editor.segmentation.updateRelationalSegmentText(0, 'multiplies x by itself')

    await editor.saveProblem()

    expect(sent()).toEqual({
      segmentation_config: {
        enabled: true,
        examples: {
          ...EXAMPLES,
          relational: { ...EXAMPLES.relational, segments: ['multiplies x by itself'] },
        },
        feedback_messages: { relational: 'Good' },
      },
      segmentation_threshold: 1,
      requires_highlevel_comprehension: true,
    })
  })

  it('turns the levels off when the author does', async () => {
    const editor = await open(STORED[0][1], true)
    editor.segmentation.setEnabled(false)

    await editor.saveProblem()

    expect(sent()).toMatchObject({
      segmentation_config: { enabled: false },
      requires_highlevel_comprehension: false,
    })
  })

  it('does not carry the levels of one problem over to the next', async () => {
    const editor = await open(STORED[2][1], true)
    editor.segmentation.loadFromProblem({ ...STORED[1][1], segmentation_enabled: false } as unknown as ProblemDetailed)
    expect(editor.segmentation.config.examples.relational.segments).toEqual([])
    expect(editor.segmentation.getFieldsForApi()).toEqual(STORED[1][1])
  })
})
