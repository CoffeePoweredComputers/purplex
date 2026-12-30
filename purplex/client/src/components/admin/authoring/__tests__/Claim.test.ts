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

const KEPT = 'result > k'

describe('the Claim tab', () => {
  it('is written from the signature to a payload', async () => {
    const { api, at, code, editor, open, stateOf, type, wrapper } = await openPanel('refute')
    expect(at('authoring-tab-tests').exists()).toBe(false)
    await type('authoring-field-title', 'Doubling')
    await type('signature-name', 'f')
    await at('signature-add').trigger('click')
    await type('signature-param-0-name', 'x')
    await type('signature-param-0-type', 'int')
    await type('signature-return', 'int')
    await code('reference_solution').setValue('def f(x: int) -> int:\n    return x * 2\n')
    expect(stateOf('claim')).toBe('empty')

    await open('claim')
    await type('authoring-field-claim_text', 'f always returns a positive number')
    expect(at('authoring-save').attributes('aria-disabled')).toBe('true')
    await at('authoring-missing-claim_predicate').trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('claim_predicate')
    await at('claim-name-result').trigger('click')
    await type('authoring-field-claim_predicate', 'result > 0')
    expect(at('authoring-save').attributes('aria-disabled')).toBe('false')
    await type('counterexample-0', '-1')
    expect(stateOf('claim')).toBe('ok')

    await editor.saveProblem()
    expect(wrapper.exists()).toBe(true)
    expect(api.createProblem.mock.calls[0][0]).toMatchObject({
      claim_text: 'f always returns a positive number',
      claim_predicate: 'result > 0',
      expected_counterexample: { x: -1 },
    })
  })

  it('puts a name where the cursor is', async () => {
    const { at, editor, open, type } = await openPanel('refute', stored('refute'))
    await open('claim')
    await type('authoring-field-claim_predicate', 'result >')
    const input = at('authoring-field-claim_predicate').element as HTMLInputElement
    input.setSelectionRange(8, 8)
    await at('claim-name-k').trigger('click')
    await flushPromises()
    expect(editor.refuteConfig.claimPredicate.value).toBe('result >k')
    input.setSelectionRange(9, 9)
    await at('claim-name-nums').trigger('click')
    expect(editor.refuteConfig.claimPredicate.value).toBe('result >k nums')
  })

  it('a stored problem without a check loads, and needs one to be saved', async () => {
    const { at, dirty, open, stateOf, type, wrapper } = await openPanel(
      'refute', stored('refute', { claim_predicate: '' }),
    )
    expect(dirty.isDirty.value).toBe(false)
    expect(stateOf('claim')).toBe('todo')
    await at('authoring-save').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('save')).toBeUndefined()
    expect(document.activeElement?.id).toBe('claim_predicate')
    expect(at('claim-predicate-needed').text()).toContain('saved without a check')

    await open('claim')
    await type('authoring-field-claim_predicate', KEPT)
    expect(at('claim-predicate-needed').exists()).toBe(false)
    await at('authoring-save').trigger('click')
    expect(wrapper.emitted('save')).toHaveLength(1)
  })

  it('emptying a stored check does not say the problem never had one', async () => {
    const { at, editor, open, stateOf, type } = await openPanel('refute', stored('refute'))
    await open('claim')
    await type('authoring-field-claim_predicate', '')
    expect(stateOf('claim')).toBe('todo')
    expect(at('authoring-save').attributes('aria-disabled')).toBe('true')
    expect(at('claim-predicate-needed').exists()).toBe(false)

    // Nor once the first check of an older problem is saved
    editor.refuteConfig.loadConfig({ claim_text: 'Always', claim_predicate: '' })
    await flushPromises()
    expect(at('claim-predicate-needed').exists()).toBe(true)
    await type('authoring-field-claim_predicate', 'result > 0')
    await editor.saveProblem()
    await type('authoring-field-claim_predicate', '')
    expect(at('claim-predicate-needed').exists()).toBe(false)
  })

  it('a stored check with an unknown name stops a save only once it is about something new', async () => {
    const { at, open, stateOf, type } = await openPanel(
      'refute', stored('refute', { claim_predicate: 'result > zero' }),
    )
    const isBlocked = () => at('authoring-save').attributes('aria-disabled') === 'true'
    expect(stateOf('claim')).toBe('error')
    expect(isBlocked()).toBe(false)
    await open('claim')
    expect(at('authoring-section-claim').text()).toContain('zero is not the result')
    await type('authoring-field-claim_predicate', 'result > nil')
    expect(isBlocked()).toBe(true)
    await type('authoring-field-claim_predicate', 'result > zero')
    expect(isBlocked()).toBe(false)
    await at('signature-edit').trigger('click')
    await type('signature-param-1-name', 'j')
    expect(isBlocked()).toBe(true)
  })

  it('says that the check is Python in the other languages', async () => {
    for (const [language, shown] of [['python', false], ['java', true], ['c', true]] as const) {
      const { at, open, wrapper } = await openPanel('refute', stored('refute', { programming_language: language }))
      await open('claim')
      expect(at('claim-language-note').exists()).toBe(shown)
      wrapper.unmount()
    }
  })
})

describe('checking the claim', () => {
  const RESULT = { ok: true, result: 2, claim_holds: false, predicate_error: null }

  it('asks on demand and shows the outcome until something changes', async () => {
    const { api, at, dirty, open, type } = await openPanel('refute', stored('refute'))
    await open('claim')
    expect(at('claim-check-result').text()).toBe('Not checked yet with this counterexample.')
    api.checkClaim.mockResolvedValue(RESULT)
    await at('claim-check').trigger('click')
    await flushPromises()
    expect(api.checkClaim).toHaveBeenCalledExactlyOnceWith({
      programming_language: 'python',
      function_signature: 'def evens(nums: list[int], k: int) -> int:',
      reference_solution: stored('refute').reference_solution,
      claim_predicate: KEPT,
      inputs: { nums: [], k: 2 },
    })
    expect(at('claim-check-returned').text()).toBe('evens([], 2) returns 2')
    expect(at('claim-check-result').classes()).toContain('ok')
    expect(at('claim-check-result').text()).toBe('result > k is false here: the claim can be disproved.')
    expect(dirty.isDirty.value).toBe(false)

    await type('authoring-field-claim_predicate', 'result >= k')
    expect(at('claim-check-returned').exists()).toBe(false)
    expect(at('claim-check-result').text()).toBe('Not checked yet with this counterexample.')
  })

  it.each([
    [{ ...RESULT, claim_holds: true }, 'warn', 'result > k is true here, so this input does not disprove the claim.'],
    [{ ...RESULT, claim_holds: null, predicate_error: 'TypeError: no' }, 'wrong', 'TypeError: no'],
    [{ ...RESULT, claim_holds: null }, 'info', 'No check written, so this input cannot be judged.'],
    [{ ok: false, error: 'IndexError: list index out of range' }, 'wrong', 'IndexError: list index out of range'],
  ])('shows %j', async (result, kind, text) => {
    const { api, at, stateOf } = await openPanel('refute', stored('refute'))
    api.checkClaim.mockResolvedValue(result)
    await at('claim-check').trigger('click')
    await flushPromises()
    expect(at('claim-check-result').classes()).toContain(kind)
    expect(at('claim-check-result').text()).toBe(text)
    // Said in the tab too, as advice
    expect(stateOf('claim')).toBe({ warn: 'stale', wrong: 'error', info: 'ok' }[kind])
    expect(at('authoring-save').attributes('aria-disabled')).toBe('false')
  })

  it('shows why the server refused, until the call changes', async () => {
    const { api, at, open, type } = await openPanel('refute', stored('refute'))
    api.checkClaim.mockRejectedValue({ error: 'k is too large' })
    await at('claim-check').trigger('click')
    await flushPromises()
    expect(at('claim-check-result').text()).toBe('k is too large')
    await open('claim')
    await type('counterexample-1', '4')
    expect(at('claim-check-result').text()).toBe('Not checked yet with this counterexample.')
  })

  it('needs a whole counterexample and a reference', async () => {
    const { api, at, code, open, type } = await openPanel('refute', stored('refute'))
    await open('claim')
    await type('counterexample-1', '')
    expect(at('claim-check-result').text()).toContain('for every parameter')
    await at('claim-check').trigger('click')
    await type('counterexample-0', '')
    expect(at('claim-check-result').text()).toBe('No counterexample entered yet.')
    await type('counterexample-0', '[1]')
    await type('counterexample-1', '1')
    await code('reference_solution').setValue('')
    expect(at('claim-check-result').text()).toContain('Needs the reference solution')
    await at('claim-check').trigger('click')
    expect(api.checkClaim).not.toHaveBeenCalled()
  })
})
