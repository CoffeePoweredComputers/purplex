import { describe, expect, it } from 'vitest'
import { parseCFamilyLiteral } from '../cFamilyLiteral'
import { toValue } from '../pythonLiteral'
import { formatValue } from '../../../../../utils/valueFormat'

function value(text: string, language: string): unknown {
  const node = parseCFamilyLiteral(text, language)
  return node === null ? undefined : toValue(node)
}

describe.each(['java', 'c'])('parseCFamilyLiteral: %s', (language) => {
  it.each([
    ['5', 5],
    ['-3', -3],
    ['+7', 7],
    ['0', 0],
    [' 12 ', 12],
    ['1.5', 1.5],
    ['-.5', -0.5],
    ['2.', 2],
    ['1e3', 1000],
    ['true', true],
    ['false', false],
    ['"hi"', 'hi'],
    ['""', ''],
    ['"it\'s"', "it's"],
    ['"a, {b} [c]"', 'a, {b} [c]'],
    ['"é😀"', 'é😀'],
    ['{1, 2, 3}', [1, 2, 3]],
    ['[1, 2, 3]', [1, 2, 3]],
    ['{1, 2,}', [1, 2]],
    ['{}', []],
    ['[]', []],
    ['{ "a" , "b" }', ['a', 'b']],
    ['{true, false}', [true, false]],
    ['{{1}, {2}}', [[1], [2]]],
  ])('reads %s', (text, expected) => {
    expect(value(text, language)).toEqual(expected)
  })

  it('keeps int and float apart', () => {
    expect(parseCFamilyLiteral('2', language)?.k).toBe('int')
    expect(parseCFamilyLiteral('2.0', language)?.k).toBe('float')
    expect(parseCFamilyLiteral('2e0', language)?.k).toBe('float')
  })

  it.each([
    '', 'True', 'False', 'None', 'null', 'NULL', 'x', 'truex',
    "'a'", "'abc'", '"open', '"a" "b"', '"a\\"', '"\\q"', '"\\u12"',
    '010', '-01', '0x1F', '10L', '1.5f', '1_000', '1 2', '1e999', '- 5',
    '{1, 2', '{1 2}', '{1,,2}', '{,}', '{1, 2]', '[1, 2}', '{"a": 1}', '(1, 2)', '1; 2',
  ])('rejects %s', (text) => {
    expect(parseCFamilyLiteral(text, language)).toBeNull()
  })

  it('reads the escapes both languages have', () => {
    expect(value(String.raw`"\n\t\r\b\f\"\'\\"`, language)).toBe('\n\t\r\b\f"\'\\')
    expect(value(String.raw`"\101\60"`, language)).toBe('A0')
    expect(value(String.raw`"\u00e9"`, language)).toBe('é')
  })

  it('rejects half a surrogate pair', () => {
    expect(value(String.raw`"\ud83d"`, language)).toBeUndefined()
    expect(value(String.raw`"\ud83d\ude00"`, language)).toBe('😀')
  })

  it.each([
    [0], [-2147483648], [1.25], [true], [''], ['say "hi"\\ \n\t'], ['é😀\u0001'], [[1, -2]],
    [['a', 'b "c"', '{,}']], [[]], [[true, false]],
  ])('reads back what formatValue displays: %j', (original) => {
    expect(value(formatValue(original, language), language)).toEqual(original)
  })
})

describe('parseCFamilyLiteral: escapes that differ', () => {
  it('reads Java\'s own', () => {
    expect(value(String.raw`"a\sb"`, 'java')).toBe('a b')
    expect(value(String.raw`"\377"`, 'java')).toBe('ÿ')
    // At most \377: a fourth-group digit starts a new character
    expect(value(String.raw`"\477"`, 'java')).toBe("'7")
    expect(value(String.raw`"\uu0041"`, 'java')).toBe('A')
    expect(value(String.raw`"\0"`, 'java')).toBe('\0')
    for (const text of [String.raw`"\x41"`, String.raw`"\a"`, String.raw`"\v"`, String.raw`"\?"`, String.raw`"\U0001F600"`]) {
      expect(value(text, 'java'), text).toBeUndefined()
    }
  })

  it('reads C\'s own', () => {
    expect(value(String.raw`"\a\v\?"`, 'c')).toBe('\x07\v?')
    expect(value(String.raw`"\x41"`, 'c')).toBe('A')
    expect(value(String.raw`"\x041!"`, 'c')).toBe('A!')
    expect(value(String.raw`"\U0001F600"`, 'c')).toBe('😀')
    for (const text of [String.raw`"\s"`, String.raw`"\uu0041"`, String.raw`"\x"`, String.raw`"\UFFFFFFFF"`]) {
      expect(value(text, 'c'), text).toBeUndefined()
    }
  })

  it('rejects a C string with NUL or a byte that is not a character', () => {
    for (const text of [String.raw`"\0"`, String.raw`"a\x0"`, String.raw`"\u0000"`, String.raw`"\377"`, String.raw`"\xff"`]) {
      expect(value(text, 'c'), text).toBeUndefined()
    }
  })
})
