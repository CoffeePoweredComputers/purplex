import { beforeEach, describe, expect, it } from 'vitest'
import { useRefuteConfig } from '../useRefuteConfig'
import { withSetup } from '@/test/setup'

const STORED = {
  claim_text: 'This function always returns a positive number',
  claim_predicate: 'result > 0',
  expected_counterexample: { x: -1, y: 'test' },
}

describe('useRefuteConfig', () => {
  let refute: ReturnType<typeof useRefuteConfig>

  beforeEach(() => {
    refute = withSetup(() => useRefuteConfig({ signature: () => 'def f(x: int, y: str) -> int' }))
  })

  it('starts empty', () => {
    expect(refute.getConfigForApi()).toEqual({ claim_text: '', claim_predicate: '' })
    expect(refute.isPredicateEdited.value).toBe(false)
    expect(refute.claimWarning.value).toBeNull()
    expect(refute.predicateError.value).toBeNull()
  })

  it('loads what is stored and leaves an unchanged counterexample alone', () => {
    refute.loadConfig(STORED)
    expect(refute.claimText.value).toBe(STORED.claim_text)
    expect(refute.claimPredicate.value).toBe('result > 0')
    expect(refute.counterexample.cells.value).toEqual(['-1', '"test"'])
    expect(refute.isPredicateEdited.value).toBe(false)
    expect(refute.getConfigForApi()).toEqual({
      claim_text: STORED.claim_text, claim_predicate: 'result > 0',
    })
  })

  it('sends an edited counterexample as an object, and an emptied one as an empty object', () => {
    refute.loadConfig(STORED)
    refute.counterexample.setCell(0, '-7')
    expect(refute.getConfigForApi().expected_counterexample).toEqual({ x: -7, y: 'test' })
    refute.counterexample.setCells(['', ''])
    expect(refute.getConfigForApi().expected_counterexample).toEqual({})
  })

  it('sends the texts without the space around them', () => {
    refute.setClaimText('  Claim with spaces  ')
    refute.setClaimPredicate('  result > 0  ')
    expect(refute.getConfigForApi()).toEqual({
      claim_text: 'Claim with spaces', claim_predicate: 'result > 0',
    })
  })

  it('forgets the last problem', () => {
    refute.loadConfig(STORED)
    refute.reset()
    expect(refute.claimText.value).toBe('')
    expect(refute.claimPredicate.value).toBe('')
    expect(refute.counterexample.isBlank.value).toBe(true)
    refute.loadConfig(STORED)
    refute.loadConfig(null)
    expect(refute.claimText.value).toBe('')
  })

  it.each([
    'This function always returns true',
    'The result will never be negative',
    'For all inputs, the output is positive',
    'Every element in the list is sorted',
    '',
  ])('has no advice for the claim %j', (claim) => {
    refute.setClaimText(claim)
    expect(refute.claimWarning.value).toBeNull()
  })

  it('advises absolute terms for a claim without them', () => {
    refute.setClaimText('The function returns a positive number')
    expect(refute.claimWarning.value).toContain('Consider using absolute terms')
  })

  it('names what a predicate can use, and what it cannot', () => {
    expect(refute.predicateNames.value).toEqual(['result', 'x', 'y'])
    refute.setClaimPredicate('len(y) == 5 and result > x')
    expect(refute.predicateError.value).toBeNull()
    refute.setClaimPredicate('result > z')
    expect(refute.isPredicateEdited.value).toBe(true)
    expect(refute.predicateError.value).toContain('z is not')
    refute.setClaimPredicate('x.__class__ == int')
    expect(refute.predicateError.value).toContain('dunder methods')
    refute.setClaimPredicate('(x > 0')
    expect(refute.predicateError.value).toContain('Mismatched parentheses')
  })
})
