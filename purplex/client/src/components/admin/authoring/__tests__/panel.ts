/** Test helper: the panel of a type as the backend declares it, with plain textareas for code. */
import { defineComponent, h, type PropType } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { vi } from 'vitest'
import debugFix from '../../../../../../../tests/integration/snapshots/activity_types/debug_fix.json'
import eipl from '../../../../../../../tests/integration/snapshots/activity_types/eipl.json'
import mcq from '../../../../../../../tests/integration/snapshots/activity_types/mcq.json'
import probeableCode from '../../../../../../../tests/integration/snapshots/activity_types/probeable_code.json'
import probeableSpec from '../../../../../../../tests/integration/snapshots/activity_types/probeable_spec.json'
import prompt from '../../../../../../../tests/integration/snapshots/activity_types/prompt.json'
import refute from '../../../../../../../tests/integration/snapshots/activity_types/refute.json'
import { useDirtyState } from '../../../../composables/admin/useDirtyState'
import { useProblemEditor } from '../../../../composables/admin/useProblemEditor'
import type { ContentApiService } from '../../../../services/contentService'
import { LANGUAGE_METADATA } from '../../../../test/languageMetadata'
import { withSetup } from '../../../../test/setup'
import type { ProblemDetailed } from '../../../../types'
import AuthoringPanel from '../AuthoringPanel.vue'
import type { AuthoringDeclaration } from '../types'

export const TYPES = [eipl, debugFix, probeableCode, probeableSpec, refute, prompt, mcq]

export type Kind =
  'eipl' | 'debug_fix' | 'probeable_code' | 'probeable_spec' | 'refute' | 'prompt' | 'mcq'

const PROBES = {
  probe_mode: 'cooldown',
  max_probes: 4,
  refill_seconds: 60,
  cooldown_attempts: 2,
  cooldown_refill: 1,
  probe_first_reminder: true,
  default_probe: { nums: [2], k: 1 },
}

/** What a stored problem of each type has beside the function and its tests. */
const OWN_FIELDS: Record<Kind, object> = {
  eipl: {},
  debug_fix: { buggy_code: 'def evens(nums, k):\n    return k\n', bug_hints: [{ level: 1, text: ' look ' }] },
  probeable_code: PROBES,
  probeable_spec: {
    ...PROBES,
    segmentation_enabled: true,
    segmentation_threshold: 2,
    segmentation_config: { enabled: true, threshold: 2, examples: {
      relational: { prompt: 'p', segments: ['all'], code_lines: [[2, 3]] },
      multi_structural: { prompt: '', segments: [], code_lines: [] },
    } },
  },
  refute: {
    test_cases: [],
    claim_text: 'The result is always larger than k',
    claim_predicate: 'result > k',
    expected_counterexample: { nums: [], k: 2 },
  },
  prompt: {
    display_mode: 'function_table',
    display_data: { schema_version: 1, calls: [{ args: [[1, 2], 3], return_value: 6 }, { args: [[], 1], return_value: 1 }] },
    image_url: '',
    image_alt_text: '',
  },
  mcq: {
    function_name: '',
    function_signature: '',
    reference_solution: '',
    test_cases: [],
    question_text: 'Which are even?',
    options: [
      { id: 'a', text: '2', is_correct: true, explanation: 'Two is even.' },
      { id: 'b', text: '3', is_correct: false, explanation: 'Three is odd.' },
      { id: 'c', text: '4', is_correct: true, explanation: '' },
    ],
    allow_multiple: true,
    shuffle_options: true,
  },
}

export function respond(url: string) {
  return Promise.resolve({
    data: url.includes('activity-types') ? { types: TYPES } : LANGUAGE_METADATA,
  })
}

const CodeEditor = defineComponent({
  props: {
    value: { type: String, default: '' },
    markers: { type: Array as PropType<{ row: number }[]>, default: () => [] },
    placeholder: { type: String, default: '' },
  },
  emits: ['update:value'],
  setup: (props, { emit }) => () => h('textarea', {
    class: 'ace_text-input',
    value: props.value,
    'data-markers': JSON.stringify(props.markers.map(({ row }) => row + 1)),
    'data-placeholder': props.placeholder,
    onInput: (event: Event) => emit('update:value', (event.target as HTMLTextAreaElement).value),
  }),
})

export function stored(type: Kind, fields: object = {}): ProblemDetailed {
  return {
    slug: 'p',
    title: 'Evens',
    description: 'd',
    difficulty: 'beginner',
    problem_type: type,
    programming_language: 'python',
    function_name: 'evens',
    function_signature: 'def evens(nums: list[int], k: int) -> int:',
    reference_solution: 'def evens(nums: list[int], k: int) -> int:\n    total = k\n    for n in nums:\n        total += n\n    return total\n',
    tags: ['a'],
    categories: [],
    test_cases: [
      { id: 1, inputs: [[1, 2], 3], expected_output: 6, description: '', is_hidden: false, is_sample: true, order: 0 },
      { id: 2, inputs: [[], 0], expected_output: 0, description: '', is_hidden: true, is_sample: true, order: 1 },
    ],
    ...OWN_FIELDS[type],
    ...fields,
  } as unknown as ProblemDetailed
}

export function fakeApi(problem: ProblemDetailed) {
  return {
    getProblem: vi.fn().mockResolvedValue(problem),
    getProblemHints: vi.fn().mockResolvedValue([]),
    createProblem: vi.fn().mockResolvedValue(problem),
    updateProblem: vi.fn().mockResolvedValue(problem),
    updateHints: vi.fn().mockResolvedValue({}),
    testProblem: vi.fn(),
    checkClaim: vi.fn(),
  }
}

/** A panel for a new problem of a type, or for a loaded one. */
export async function openPanel(type: Kind, problem?: ProblemDetailed) {
  const api = fakeApi(problem ?? stored(type))
  const { editor, dirty } = withSetup(() => {
    const created = useProblemEditor({ api: api as unknown as ContentApiService })
    return { editor: created, dirty: useDirtyState(created) }
  })
  await editor.loadActivityTypes()
  if (problem) {
    await editor.loadProblem(problem.slug)
  } else {
    editor.changeProblemType(type)
  }
  await flushPromises()
  dirty.markClean()
  const wrapper = mount(AuthoringPanel, {
    attachTo: document.body,
    props: {
      editor, declaration: editor.declaration.value as AuthoringDeclaration, dirty: false, saving: false,
    },
    global: { stubs: { Editor: CodeEditor, PyTutorModal: true } },
  })
  await flushPromises()

  const at = (id: string) => wrapper.find(`[data-testid="${id}"]`)
  return {
    api,
    editor,
    dirty,
    wrapper,
    at,
    open: (section: string) => at(`authoring-tab-${section}`).trigger('click'),
    stateOf: (section: string) => at(`authoring-tab-${section}`).attributes('data-state'),
    type: async (id: string, text: string) => {
      await at(id).setValue(text)
      await flushPromises()
    },
    code: (id: string) => wrapper.find<HTMLTextAreaElement>(`#${id} textarea`),
  }
}
