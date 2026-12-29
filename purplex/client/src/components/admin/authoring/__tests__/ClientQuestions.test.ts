import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import axios from 'axios'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../../../composables/useProgrammingLanguages'
import { openPanel, respond, stored } from './panel'

vi.mock('axios', () => ({ default: { get: vi.fn(), put: vi.fn() } }))

beforeEach(async () => {
  resetProgrammingLanguagesCache()
  vi.mocked(axios.get).mockImplementation(respond)
  await loadProgrammingLanguages()
})

afterEach(() => {
  resetProgrammingLanguagesCache()
  document.body.innerHTML = ''
})

const KINDS = ['probeable_code', 'probeable_spec'] as const
type Panel = Awaited<ReturnType<typeof openPanel>>

const valueOf = (at: Panel['at'], id: string) => (at(id).element as HTMLInputElement).value
const isSaveBlocked = (at: Panel['at']) => at('authoring-save').attributes('aria-disabled') === 'true'

describe.each(KINDS)('the Questions tab (%s)', (kind) => {
  it('shows the limits of the chosen mode and keeps what is typed', async () => {
    const { at, editor, open, stateOf, type } = await openPanel(kind, stored(kind))
    await open('probes')
    expect(at('probe-mode-cooldown').attributes('aria-pressed')).toBe('true')
    expect(valueOf(at, 'authoring-field-max_probes')).toBe('4')
    expect(valueOf(at, 'authoring-field-cooldown_attempts')).toBe('2')
    expect(at('authoring-field-refill_seconds').exists()).toBe(false)

    await at('probe-mode-timed').trigger('click')
    expect(at('authoring-field-cooldown_attempts').exists()).toBe(false)
    await type('authoring-field-refill_seconds', '5')
    expect(valueOf(at, 'authoring-field-refill_seconds')).toBe('5')
    expect(at('authoring-section-probes').text()).toContain('Between 10 and 1800.')
    expect(stateOf('probes')).toBe('error')
    expect(isSaveBlocked(at)).toBe(true)
    await type('authoring-field-max_probes', '')
    expect(at('authoring-section-probes').text()).toContain('At least 1.')

    // A limit that is not used does not matter: the stored one is sent
    await at('probe-mode-explore').trigger('click')
    expect(isSaveBlocked(at)).toBe(false)
    expect(editor.buildPayload()).toMatchObject({
      probe_mode: 'explore', max_probes: 4, refill_seconds: 60,
    })
    await at('probe-mode-timed').trigger('click')
    await type('authoring-field-max_probes', '7')
    await type('authoring-field-refill_seconds', '30')
    await at('authoring-field-probe_first_reminder').setValue(false)
    expect(isSaveBlocked(at)).toBe(false)
    expect(editor.buildPayload()).toMatchObject({
      probe_mode: 'timed', max_probes: 7, refill_seconds: 30, probe_first_reminder: false,
    })
  })

  it('says which question students see first', async () => {
    const { at, editor, open, type } = await openPanel(kind, stored(kind))
    await open('probes')
    const note = () => at('default-probe-note').text()
    expect(note()).toBe('Students first see evens([2], 1).')
    expect(editor.buildPayload()).not.toHaveProperty('default_probe')

    await type('default-probe-1', '')
    expect(note()).toBe('Fill in every value, or leave them all empty.')
    expect(at('default-probe-1').classes()).toContain('is-missing')
    expect(isSaveBlocked(at)).toBe(true)

    await type('default-probe-0', '')
    expect(isSaveBlocked(at)).toBe(false)
    expect(note()).toBe('Empty, so students first see your first example test: evens([1, 2], 3).')
    expect(editor.buildPayload().default_probe).toBeNull()

    // A hidden test is never shown, also when it is an example
    editor.testCases.removeTestCase(0)
    await flushPromises()
    expect(note()).toContain('there is no example test')
  })

  it('goes to a first question that does not fit', async () => {
    const { at, open, type } = await openPanel(kind, stored(kind))
    await open('probes')
    await type('default-probe-0', '[1, "a"]')
    await open('basics')
    await at('authoring-missing-default_probe').trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('default_probe_0')
  })

  it('keeps a first question that cannot be shown', async () => {
    const { api, at, editor, open } = await openPanel(kind, stored(kind, {
      default_probe: { nums: [1], k: 2 ** 60 },
    }))
    await open('probes')
    expect(at('default-probe-note').text()).toContain('It is kept until you type another one.')
    await editor.saveProblem()
    expect(api.updateProblem.mock.calls[0][1]).not.toHaveProperty('default_probe')
  })

  it('follows the signature and asks the author to look again', async () => {
    const { at, editor, open, stateOf } = await openPanel(kind, stored(kind))
    await at('signature-edit').trigger('click')
    await at('signature-param-0-remove').trigger('click')
    await flushPromises()
    expect(editor.buildPayload().default_probe).toEqual({ k: 1 })
    expect(stateOf('probes')).toBe('stale')
    await open('probes')
    await at('authoring-still-right').trigger('click')
    await flushPromises()
    expect(stateOf('probes')).toBe('ok')
  })

  it('explains how to write the request in Basics', async () => {
    const { at } = await openPanel(kind)
    expect(at('basics-client-guide').text()).toContain('Leave it incomplete on purpose')
  })
})

it('other types have no such explanation', async () => {
  const { at } = await openPanel('eipl')
  expect(at('basics-client-guide').exists()).toBe(false)
})

describe('trying a question', () => {
  it('asks the reference and shows the answer until something changes', async () => {
    const { api, at, code, dirty, type } = await openPanel('probeable_code', stored('probeable_code'))
    expect(at('try-question-ask').attributes('aria-disabled')).toBe('true')
    await at('try-question-ask').trigger('click')
    expect(api.testProblem).not.toHaveBeenCalled()

    await type('try-question-0', '[1, 2]')
    await type('try-question-1', '3')
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: false, actual_output: 6 }] })
    await at('try-question-ask').trigger('click')
    await flushPromises()
    expect(api.testProblem.mock.calls[0][0]).toMatchObject({
      function_name: 'evens', test_cases: [{ inputs: [[1, 2], 3], expected_output: 0 }],
    })
    expect(at('try-question-result').text()).toBe('evens([1, 2], 3) → 6')
    expect(dirty.isDirty.value).toBe(false)

    await type('try-question-1', '4')
    expect(at('try-question-result').text()).toBe('The client answers from your reference.')
    await type('try-question-1', '3')
    expect(at('try-question-result').text()).toBe('evens([1, 2], 3) → 6')
    await code('reference_solution').setValue('def evens(nums, k):\n    return 1\n')
    expect(at('try-question-result').text()).toBe('The client answers from your reference.')
    expect(at('try-question-to-test').exists()).toBe(false)
  })

  it('says why there is no answer', async () => {
    const { api, at, code, type } = await openPanel('probeable_code', stored('probeable_code'))
    await type('try-question-0', '[]')
    await type('try-question-1', '3')
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: false, error: 'ZeroDivisionError' }] })
    await at('try-question-1').trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(at('try-question-result').text()).toBe('ZeroDivisionError')
    await type('try-question-1', '4')
    expect(at('try-question-result').text()).toBe('The client answers from your reference.')
    await code('reference_solution').setValue('')
    expect(at('try-question-result').text()).toBe('Needs a reference solution.')
  })

  it.each(['python', 'java'])('puts the question and its answer in a test (%s)', async (language) => {
    const { api, at, editor, type } = await openPanel('probeable_spec', stored('probeable_spec', {
      programming_language: language,
      function_signature: 'def f(on: bool, s: str) -> bool:',
      test_cases: [],
      default_probe: null,
    }))
    await type('try-question-0', language === 'java' ? 'true' : 'True')
    await type('try-question-1', '"42"')
    api.testProblem.mockResolvedValue({ results: [{ isSuccessful: true, actual_output: false }] })
    await at('try-question-ask').trigger('click')
    await flushPromises()
    await at('try-question-to-test').trigger('click')
    await flushPromises()
    expect(at('authoring-section-tests').exists()).toBe(true)
    expect(editor.buildPayload().test_cases).toMatchObject([
      { inputs: [true, '42'], expected_output: false, is_hidden: false, is_sample: false },
    ])
    expect(at('authoring-save').attributes('aria-disabled')).toBe('false')

    await at('try-question-to-first').trigger('click')
    await flushPromises()
    expect(at('authoring-section-probes').exists()).toBe(true)
    expect(editor.buildPayload().default_probe).toEqual({ on: true, s: '42' })
  })

  it('makes room for the signature form', async () => {
    const { at } = await openPanel('probeable_code', stored('probeable_code'))
    expect(at('try-question').exists()).toBe(true)
    expect(at('authoring-foot-later').exists()).toBe(false)
    await at('signature-edit').trigger('click')
    expect(at('try-question').exists()).toBe(false)
    // And says where it is
    expect(at('authoring-foot-later').text()).toBe('"Try a question" appears here after you press "Done".')
    await at('signature-done').trigger('click')
    expect(at('try-question').exists()).toBe(true)
  })
})
