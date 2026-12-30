import { describe, expect, it } from 'vitest'
import { ref } from 'vue'
import { useArgValues } from '../useArgValues'
import { withSetup } from '@/test/setup'

const SIGNATURE = 'def f(xs: list[int], label: str, on: bool) -> str:'
const VALUE = { xs: [1, 2], label: 'a, "b"', on: true }

function make(signature = SIGNATURE, language: string | null = null) {
  const context = { signature: ref(signature), language: ref(language) }
  const call = withSetup(() => useArgValues({
    signature: () => context.signature.value, language: () => context.language.value,
  }))
  return { call, ...context }
}

describe('useArgValues', () => {
  it.each<[string | null, string[]]>([
    [null, ['[1, 2]', String.raw`"a, \"b\""`, 'True']],
    ['java', ['{1, 2}', String.raw`"a, \"b\""`, 'true']],
    ['c', ['{1, 2}', String.raw`"a, \"b\""`, 'true']],
  ])('shows a saved call in %s and reads the same values back', (language, cells) => {
    const { call } = make(SIGNATURE, language)
    call.load(VALUE)
    expect(call.cells.value).toEqual(cells)
    expect(call.value.value).toEqual(VALUE)
    expect(call.inOrder.value).toEqual([[1, 2], 'a, "b"', true])
    expect(call.issues.value).toEqual([null, null, null])
    expect(call.isChanged.value).toBe(false)
  })

  it.each<[string, Record<string, unknown>, string]>([
    ['def f(v: list[float]) -> int', { v: [1e16, 0.5] }, '[1e+16, 0.5]'],
    ['def f(v: dict[bool, int]) -> int', { v: { true: 1 } }, '{True: 1}'],
  ])('shows a saved value of %s', (signature, value, text) => {
    const { call } = make(signature)
    call.load(value)
    expect(call.cells.value).toEqual([text])
    expect(call.isUnshown.value).toBe(false)
  })

  it.each([null, undefined, {}, ''])('nothing is saved: %j', (saved) => {
    const { call } = make()
    call.load(saved)
    expect(call.isBlank.value).toBe(true)
    expect(call.isUnshown.value).toBe(false)
    expect(call.isChanged.value).toBe(false)
    expect(call.issues.value).toEqual([null, null, null])
    expect(call.value.value).toBeNull()
  })

  it.each<[string, unknown]>([
    ['an integer JavaScript has rounded', { x: 2 ** 60 }],
    ['another parameter', { y: 1 }],
    ['more than the parameters', { x: 1, y: 1 }],
    ['a list', [1]],
    ['a text', '{"x": 1}'],
  ])('keeps a saved call it cannot show, until the author types: %s', (_, saved) => {
    const { call } = make('def f(x: int) -> int')
    call.load(saved)
    expect(call.isUnshown.value).toBe(true)
    expect(call.isChanged.value).toBe(false)
    expect(call.issues.value).toEqual([null])

    call.setCell(0, '5')
    expect(call.isUnshown.value).toBe(false)
    expect(call.isChanged.value).toBe(true)
    expect(call.value.value).toEqual({ x: 5 })
    // Emptied again, the saved one is to go
    call.setCell(0, '')
    expect(call.isChanged.value).toBe(true)
    expect(call.value.value).toBeNull()
  })

  it('needs every value once there is one', () => {
    const { call } = make()
    call.setCell(1, 'a')
    expect(call.issues.value.map(issue => issue?.kind)).toEqual(['missing', undefined, 'missing'])
    expect(call.issues.value[0]?.message).toBe('xs is missing.')
    expect(call.value.value).toBeNull()
  })

  it.each<[string, string | null, string[], number]>([
    ['a wrong type in Python', null, ['["a"]', 'a', 'True'], 0],
    ['a wrong type in Java', 'java', ['{1.5}', '"a"', 'true'], 0],
    ['a wrong type in C', 'c', ['{1}', '"a"', '1'], 2],
    ['an int over 32 bits in Java', 'java', ['{2147483648}', '"a"', 'true'], 0],
  ])('refuses %s', (_, language, cells, wrong) => {
    const { call } = make(SIGNATURE, language)
    call.setCells(cells)
    expect(call.issues.value.map(issue => issue?.kind ?? null))
      .toEqual([0, 1, 2].map(i => i === wrong ? 'error' : null))
    expect(call.value.value).toBeNull()
  })

  it('an empty text is typed in quotes', () => {
    const { call } = make('def f(s: str) -> int')
    call.setCell(0, '""')
    expect(call.value.value).toEqual({ s: '' })
  })

  it('follows the parameters of the signature', () => {
    const { call, signature } = make('def f(a: int, b: int) -> int')
    call.load({ a: 1, b: 2 })
    // Renamed: the same values under the new name
    signature.value = 'def f(first: int, b: int) -> int'
    expect(call.value.value).toEqual({ first: 1, b: 2 })
    expect(call.isChanged.value).toBe(true)

    signature.value = 'def f(first: int, c: int, b: int) -> int'
    call.insertParameter(1)
    expect(call.cells.value).toEqual(['1', '', '2'])
    signature.value = 'def f(c: int, b: int) -> int'
    call.removeParameter(0)
    expect(call.cells.value).toEqual(['', '2'])

    signature.value = 'def f(a: int, b: int) -> int'
    call.setCells(['1', '2'])
    expect(call.isChanged.value).toBe(false)
  })

  it('reads the cells again when the language changes', () => {
    const { call, language } = make('def f(on: bool) -> int')
    call.load({ on: true })
    language.value = 'java'
    expect(call.issues.value[0]?.kind).toBe('error')
    expect(call.isChanged.value).toBe(true)
  })
})
