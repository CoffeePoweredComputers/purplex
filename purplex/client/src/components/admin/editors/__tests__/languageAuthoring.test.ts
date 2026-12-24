import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import BasicInfoSection from '../shared/BasicInfoSection.vue'
import SignatureForm from '../shared/SignatureForm.vue'
import TestCasesSection from '../shared/TestCasesSection.vue'
import DebugFixProblemEditor from '../DebugFixProblemEditor.vue'
import ProbeableCodeProblemEditor from '../ProbeableCodeProblemEditor.vue'
import ProbeableSpecProblemEditor from '../ProbeableSpecProblemEditor.vue'
import PromptProblemEditor from '../PromptProblemEditor.vue'
import RefuteProblemEditor from '../RefuteProblemEditor.vue'
import { useProblemEditor } from '../../../../composables/admin/useProblemEditor'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../../../composables/useProgrammingLanguages'
import type { ContentApiService } from '../../../../services/contentService'
import { LANGUAGE_METADATA } from '../../../../test/languageMetadata'
import { withSetup } from '../../../../test/setup'
import type { ProblemDetailed, TestExecutionResult } from '../../../../types'

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}))

const PORTABLE = [
  'int', 'float', 'bool', 'str', 'list[int]', 'list[float]', 'list[bool]', 'list[str]',
]

const METADATA = {
  ...LANGUAGE_METADATA,
  languages: LANGUAGE_METADATA.languages.map(language => ({
    ...language,
    signature_types: PORTABLE,
  })),
}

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
  vi.mocked(axios.get).mockResolvedValue({ data: METADATA })
  await loadProgrammingLanguages()
})

afterEach(() => {
  resetProgrammingLanguagesCache()
})

describe('BasicInfoSection: language selector', () => {
  it('shows the languages a type supports', async () => {
    const editor = makeEditor()
    editor.form.updateField('problem_type', 'debug_fix')
    const wrapper = mount(BasicInfoSection, { props: { editor } })
    await flushPromises()
    const options = wrapper.findAll('#programming_language option')
    expect(options.map(option => option.text())).toEqual(['Python', 'Java', 'C'])
    expect((wrapper.find('#programming_language').element as HTMLSelectElement).value).toBe('python')

    await wrapper.find('#programming_language').setValue('java')
    expect(editor.programmingLanguage.value).toBe('java')
    expect(editor.isDefaultLanguage.value).toBe(false)
  })

  it('is not shown for a Python-only type', async () => {
    const editor = makeEditor()
    editor.form.updateField('problem_type', 'mcq')
    const wrapper = mount(BasicInfoSection, { props: { editor } })
    await flushPromises()
    expect(wrapper.find('#programming_language').exists()).toBe(false)
  })

  it('shows the server\'s language error under the selector', async () => {
    const editor = makeEditor()
    editor.form.updateField('problem_type', 'debug_fix')
    editor.languageError.value = 'The programming language cannot be changed because this problem has 3 student submission(s).'
    const wrapper = mount(BasicInfoSection, { props: { editor } })
    await flushPromises()
    expect(wrapper.find('#programming_language_error').text()).toContain('3 student submission(s)')
  })

  it('goes back to Python when the type changes to one without the language', () => {
    const editor = makeEditor()
    editor.form.updateField('problem_type', 'debug_fix')
    editor.setProgrammingLanguage('c')
    editor.changeProblemType('eipl')
    expect(editor.programmingLanguage.value).toBe('c')
    editor.changeProblemType('mcq')
    expect(editor.programmingLanguage.value).toBeNull()
  })
})

describe('SignatureForm', () => {
  it('writes the canonical def string and shows the Java signature', async () => {
    const editor = makeEditor()
    editor.setProgrammingLanguage('java')
    const wrapper = mount(SignatureForm, { props: { editor } })

    await wrapper.find('#function_signature').setValue('countEvens')
    await wrapper.findAll('button').find(button => button.text().includes('Add parameter'))!.trigger('click')
    const row = wrapper.find('.param-row')
    await row.find('input').setValue('nums')
    await row.find('select').setValue('list[int]')
    await wrapper.find('#signature_return_type').setValue('int')

    expect(editor.form.form.function_signature).toBe('def countEvens(nums: list[int]) -> int:')
    expect((wrapper.find('#signature_rendered').element as HTMLInputElement).value).toBe(
      'public static int countEvens(int[] nums)',
    )
    expect(wrapper.find('.signature-errors').exists()).toBe(false)
    // The test cases see the parameters through the canonical signature
    expect(editor.signature.functionParameters.value.map(p => p.type)).toEqual(['list[int]'])
    expect(editor.extractFunctionName()).toBe('countEvens')
  })

  it('repopulates from a loaded signature and labels types in C', async () => {
    const editor = makeEditor()
    editor.setProgrammingLanguage('c')
    const wrapper = mount(SignatureForm, { props: { editor } })
    editor.form.setForm({ function_signature: 'def total(xs: List[float], scale: float) -> float:' })
    await flushPromises()

    expect((wrapper.find('#function_signature').element as HTMLInputElement).value).toBe('total')
    const selects = wrapper.findAll('.param-row select')
    expect(selects.map(select => (select.element as HTMLSelectElement).value)).toEqual(['list[float]', 'float'])
    expect(selects[0].findAll('option').map(option => option.text())).toContain('double[]')
    expect((wrapper.find('#signature_rendered').element as HTMLInputElement).value).toBe(
      'double total(const double* xs, int xs_len, double scale)',
    )
    // C cannot return a list of strings
    const returnOptions = wrapper.find('#signature_return_type').findAll('option').map(o => o.attributes('value'))
    expect(returnOptions).not.toContain('list[str]')
  })

  it('reports reserved and invalid names', async () => {
    const editor = makeEditor()
    editor.setProgrammingLanguage('java')
    editor.form.setForm({ function_signature: 'def class(2x: int) -> int:' })
    const wrapper = mount(SignatureForm, { props: { editor } })
    await flushPromises()
    const text = wrapper.find('.signature-errors').text()
    expect(text).toContain('"class" is a reserved word in Java.')
    expect(wrapper.find('#signature_rendered').element.getAttribute('value') ?? '').toBe('')
  })
})

describe('DebugFixProblemEditor by language', () => {
  const stubs = {
    Editor: true,
    BasicInfoSection: true,
    TestCasesSection: true,
    EditorToolbar: true,
  }

  it('keeps the free-text def input for Python', async () => {
    const editor = makeEditor()
    const wrapper = mount(DebugFixProblemEditor, {
      props: { editor, slug: null, isEditing: false },
      global: { stubs },
    })
    await flushPromises()
    expect(wrapper.findComponent(SignatureForm).exists()).toBe(false)
    expect(wrapper.find('input#function_signature').attributes('placeholder')).toBeTruthy()
    expect(editor.codePlaceholder.value).toBe('')
  })

  it('shows the signature form and a starter placeholder for Java', async () => {
    const editor = makeEditor()
    editor.setProgrammingLanguage('java')
    editor.form.setForm({ function_signature: 'def isEven(n: int) -> bool:' })
    const wrapper = mount(DebugFixProblemEditor, {
      props: { editor, slug: null, isEditing: false },
      global: { stubs },
    })
    await flushPromises()
    expect(wrapper.findComponent(SignatureForm).exists()).toBe(true)
    expect(editor.codePlaceholder.value).toBe(
      'public static boolean isEven(int n) {\n    // write the solution here\n}',
    )
  })
})

describe.each([
  ['probeable_code', ProbeableCodeProblemEditor],
  ['probeable_spec', ProbeableSpecProblemEditor],
  ['refute', RefuteProblemEditor],
])('%s editor by language', (problemType, component) => {
  const stubs = {
    Editor: true,
    TestCasesSection: true,
    EditorToolbar: true,
    SegmentationConfigSection: true,
  }

  async function mountEditor(language: string | null) {
    const editor = makeEditor()
    editor.form.updateField('problem_type', problemType)
    editor.form.updateField('function_signature', 'def isEven(n: int) -> bool:')
    editor.setProgrammingLanguage(language)
    const wrapper = mount(component as typeof RefuteProblemEditor, {
      props: { editor, slug: null, isEditing: false },
      global: { stubs },
    })
    await flushPromises()
    return { editor, wrapper }
  }

  it('offers the languages and switches to the signature form', async () => {
    const { editor, wrapper } = await mountEditor(null)
    expect(wrapper.findAll('#programming_language option').map(o => o.text())).toEqual(['Python', 'Java', 'C'])
    expect(wrapper.findComponent(SignatureForm).exists()).toBe(false)
    expect((wrapper.find('input#function_signature').element as HTMLInputElement).value).toBe('def isEven(n: int) -> bool:')

    await wrapper.find('#programming_language').setValue('c')
    expect(editor.programmingLanguage.value).toBe('c')
    expect((wrapper.find('#signature_rendered').element as HTMLInputElement).value).toBe('bool isEven(int n)')
    const code = wrapper.findComponent({ name: 'Editor' })
    expect(code.props('language')).toBe('c')
    expect(code.props('placeholder')).toBe('bool isEven(int n) {\n    // write the solution here\n}')
  })

  it('shows the server\'s language lock message', async () => {
    const { editor, wrapper } = await mountEditor('java')
    editor.languageError.value = 'The programming language cannot be changed'
    await flushPromises()
    expect(wrapper.find('#programming_language_error').text()).toContain('cannot be changed')
  })
})

describe('RefuteProblemEditor: predicate language note', () => {
  it.each([
    [null, false],
    ['java', true],
    ['c', true],
  ])('language %s: %s', async (language, shown) => {
    const editor = makeEditor()
    editor.setProgrammingLanguage(language)
    const wrapper = mount(RefuteProblemEditor, {
      props: { editor, slug: null, isEditing: false },
      global: { stubs: { Editor: true, BasicInfoSection: true, EditorToolbar: true } },
    })
    await flushPromises()
    const note = wrapper.find('#claim_predicate_language_note')
    expect(note.exists()).toBe(shown)
    if (shown) {
      expect(note.text()).toContain('Python expression')
    }
  })
})

describe('TestCasesSection: a failed test', () => {
  function failureText(language: string | null): string {
    const editor = makeEditor()
    editor.setProgrammingLanguage(language)
    editor.testCases.addTestCase(1)
    editor.ui.setTestResults({
      results: [{ isSuccessful: false, expected_output: [1, 2], actual_output: [true, false] }],
    } as unknown as TestExecutionResult)
    return mount(TestCasesSection, { props: { editor } }).find('.failure-msg').text()
  }

  it.each(['java', 'c'])('writes the values in %s', (language) => {
    const text = failureText(language)
    expect(text).toContain('{1, 2}')
    expect(text).toContain('{true, false}')
  })

  it('leaves Python as it was', () => {
    const text = failureText(null)
    expect(text).toContain('[1,2]')
    expect(text).toContain('[true,false]')
  })
})

describe('PromptProblemEditor: function table preview', () => {
  const stubs = {
    Editor: true,
    BasicInfoSection: true,
    TestCasesSection: true,
    EditorToolbar: true,
    SignatureForm: true,
  }

  async function mountTable(language: string | null) {
    const editor = makeEditor()
    if (language) {
      editor.setProgrammingLanguage(language)
    }
    editor.form.setForm({ function_signature: 'def maxOf(a: list[int], b: bool) -> int:' })
    editor.promptConfig.setDisplayMode('function_table')
    editor.promptConfig.setFunctionCalls([{ args: [[1, 2], true], return_value: 2 }])
    const wrapper = mount(PromptProblemEditor, {
      props: { editor, slug: null, isEditing: false },
      global: { stubs },
    })
    await flushPromises()
    return { editor, wrapper }
  }

  async function previewCall(language: string | null): Promise<string> {
    const { wrapper } = await mountTable(language)
    return wrapper.find('.table-preview code').text()
  }

  it.each(['java', 'c'])('shows and takes %s literals in the call fields', async (language) => {
    const { editor, wrapper } = await mountTable(language)
    const [args, returned] = wrapper.findAll('.call-row input')
    expect((args.element as HTMLInputElement).value).toBe('{1, 2}, true')

    await args.setValue('{3, 4}, false')
    await returned.setValue('{"a"}')
    expect(editor.promptConfig.functionCalls.value).toEqual([
      { args: [[3, 4], false], return_value: ['a'] },
    ])
    // JSON still works
    await args.setValue('[5], true')
    expect(editor.promptConfig.functionCalls.value[0].args).toEqual([[5], true])
  })

  it('keeps JSON in the Python call fields', async () => {
    const { editor, wrapper } = await mountTable(null)
    const [args] = wrapper.findAll('.call-row input')
    expect((args.element as HTMLInputElement).value).toBe('[1,2], true')
    await args.setValue('{3, 4}, false')
    expect(editor.promptConfig.functionCalls.value[0].args).toEqual([[1, 2], true])
  })

  it('writes the calls in the problem\'s language', async () => {
    expect(await previewCall('java')).toBe('f({1, 2}, true)')
    expect(await previewCall('c')).toBe('f({1, 2}, true)')
  })

  it('leaves Python as it was', async () => {
    expect(await previewCall(null)).toBe('f(a=[1, 2], b=True)')
  })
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

    await editor.testProblem()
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
    await editor.testProblem()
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
