import { describe, expect, it } from 'vitest'
import { ref } from 'vue'
import SubgoalHighlightProcessor from '../hintProcessors/SubgoalHighlightProcessor'
import { useEditorHints } from '../../composables/useEditorHints'

const JAVA_CODE = [
  'static int countEvens(int[] nums) {',
  '    int count = 0;',
  '    for (int n : nums) {',
  '        if (n % 2 == 0) count++;',
  '    }',
  '    return count;',
  '}',
].join('\n')

const SUBGOALS = [
  { line_start: 2, line_end: 2, explanation: 'Start a counter' },
  { line_start: 3, line_end: 5, explanation: 'Count the even numbers' },
]

describe('Subgoal Highlight comment prefix', () => {
  it('writes STEP lines with the given prefix', () => {
    const result = new SubgoalHighlightProcessor().processHint({
      code: JAVA_CODE,
      subgoals: SUBGOALS,
      comment_prefix: '//',
    })

    expect(result.success).toBe(true)
    const lines = result.code!.split('\n')
    expect(lines[1]).toBe('    // STEP 1: Start a counter')
    expect(lines[3]).toBe('    // STEP 2: Count the even numbers')
    expect(result.code).not.toContain('#')
  })

  it('keeps the Python prefix when none is given', () => {
    const result = new SubgoalHighlightProcessor().processHint({
      code: 'def f(x):\n    y = x\n    return y',
      subgoals: [{ line_start: 2, line_end: 2, explanation: 'Copy' }],
    })

    expect(result.code!.split('\n')[1]).toBe('    # STEP 1: Copy')
  })

  it('an empty prefix (unknown language) falls back to the Python prefix', () => {
    const result = SubgoalHighlightProcessor.addSubgoalComments(
      'a\nb', [{ line_start: 1, line_end: 1, explanation: 'A' }], ''
    )
    expect(result.code!.split('\n')[0]).toBe('# STEP 1: A')
  })

  it('useEditorHints passes the language prefix to the processor', async () => {
    const prefix = ref('//')
    const hints = useEditorHints(ref(null), ref(JAVA_CODE), {
      commentPrefix: () => prefix.value,
    })

    expect(await hints.applyHint('subgoal_highlight', { content: { subgoals: SUBGOALS } })).toBe(true)
    expect(hints.modifiedCode.value).toContain('    // STEP 1: Start a counter')

    // The prefix is read again when hints are reapplied.
    prefix.value = '#'
    await hints.reapplyAllHints()
    expect(hints.modifiedCode.value).toContain('    # STEP 1: Start a counter')
  })

  it('useEditorHints without the option keeps the Python prefix', async () => {
    const hints = useEditorHints(ref(null), ref('def f(x):\n    y = x\n    return y'))
    await hints.applyHint('subgoal_highlight', {
      content: { subgoals: [{ line_start: 2, line_end: 2, explanation: 'Copy' }] },
    })
    expect(hints.modifiedCode.value).toContain('    # STEP 1: Copy')
  })
})
