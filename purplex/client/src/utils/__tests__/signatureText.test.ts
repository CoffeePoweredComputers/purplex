import { describe, expect, it } from 'vitest'
import {
  buildSignatureText,
  declaredType,
  emptyParam,
  emptySignatureText,
  parseSignatureText,
  type SignatureText,
  withReturnType,
  withType,
} from '../signatureText'

function read(signature: string): SignatureText {
  const parsed = parseSignatureText(signature)
  if (!parsed) {
    throw new Error(`not a signature: ${signature}`)
  }
  return parsed
}

/** Stored signature, its parameters as [name, type], its return type. */
const STORED: Array<[string, Array<[string, string]>, string]> = [
  ['def f(x: int) -> int:', [['x', 'int']], 'int'],
  ['def f(x: int) -> int', [['x', 'int']], 'int'],
  ['f(x: int) -> int', [['x', 'int']], 'int'],
  ['def f():', [], ''],
  ['def f(x):', [['x', 'Any']], ''],
  ['def f(x, y: int, z):', [['x', 'Any'], ['y', 'int'], ['z', 'Any']], ''],
  ['def f(x:int)->int:', [['x', 'int']], 'int'],
  ['def f(d: dict[str, int], n: int) -> Dict[str, List[int]]:', [['d', 'dict[str, int]'], ['n', 'int']], 'Dict[str, List[int]]'],
  ['def f(x: int = 3, s: str = "a, b)") -> tuple[int, str]', [['x', 'int'], ['s', 'str']], 'tuple[int, str]'],
  ['def f(x: int = None) -> int | None:', [['x', 'Optional[int]']], 'int | None'],
  ['def f(x: Optional[int] = None) -> None:', [['x', 'Optional[int]']], 'None'],
  ['def f(t: tuple = (1, 2), sep="a:b") -> "list[int]":', [['t', 'tuple'], ['sep', 'Any']], '"list[int]"'],
  ['def f(xs: List[int]) -> List[int]:', [['xs', 'List[int]']], 'List[int]'],
  ['def naïve(é: int) -> int:', [['é', 'int']], 'int'],
]

describe('reading a stored signature', () => {
  it.each(STORED)('%s', (signature, params, returns) => {
    const parsed = read(signature)
    expect(parsed.params.map(param => [param.name, declaredType(param)])).toEqual(params)
    expect(parsed.returns).toBe(returns)
  })

  it.each(STORED)('gives the same text back: %s', (signature) => {
    expect(buildSignatureText(read(signature))).toBe(signature)
  })

  it('reads a signature over several lines, with a trailing comma', () => {
    const parsed = read('def f(\n    xs: list[int],\n    n: int = 2,\n) -> int:')
    expect(parsed.params.map(param => param.name)).toEqual(['xs', 'n'])
    expect(parsed.returns).toBe('int')
  })

  it('reads the def line below an import or a comment', () => {
    const text = 'from typing import List\n# counts (all) of them\ndef f(xs: List[int]) -> int:'
    const parsed = read(text)
    expect(parsed.name).toBe('f')
    expect(parsed.params.map(param => param.name)).toEqual(['xs'])
    expect(buildSignatureText(parsed)).toBe(text)
  })

  it.each(['', '   ', 'not a signature', 'def f(x: int', 'f(x) + 1', '(x: int) -> int', 'lambda x: (x)'])(
    'does not take %j for one', (text) => {
      expect(parseSignatureText(text)).toBeNull()
    })
})

describe('editing one part', () => {
  const STORED_TEXT = 'f(xs: List[int], d:dict[str, int]={}, n: int = 3, u) -> List[int]'

  it('keeps the other parameters, def and the colon as written', () => {
    const parsed = read(STORED_TEXT)
    parsed.params[2] = withType(parsed.params[2], 'float')
    expect(buildSignatureText(parsed))
      .toBe('f(xs: List[int], d:dict[str, int]={}, n: float, u) -> List[int]')
  })

  it('keeps the type and default of a renamed parameter', () => {
    const parsed = read(STORED_TEXT)
    parsed.params[1].name = 'counts'
    expect(buildSignatureText(parsed))
      .toBe('f(xs: List[int], counts:dict[str, int]={}, n: int = 3, u) -> List[int]')
  })

  it('changes only the return type', () => {
    expect(buildSignatureText(withReturnType(read('def f(x: List[int]):'), 'int')))
      .toBe('def f(x: List[int]) -> int:')
  })

  it('writes a new signature with def and a colon, and reads it back unfinished', () => {
    const signature = emptySignatureText()
    signature.params.push(emptyParam())
    expect(buildSignatureText(signature)).toBe('def (:):')
    // No type chosen yet, which is not the type Any
    expect(read('def (:):')).toMatchObject({ params: [{ name: '', annotation: '' }], returns: '' })

    signature.name = 'f'
    signature.params[0] = { ...withType(signature.params[0], 'int'), name: 'x' }
    expect(buildSignatureText(withReturnType(signature, 'bool'))).toBe('def f(x: int) -> bool:')
  })
})
