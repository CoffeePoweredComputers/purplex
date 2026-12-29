import { describe, expect, it } from 'vitest'
import { formatCall, formatValue, isPythonLanguage } from '../valueFormat'
import { formatTestValueAsPython, formatTestValue as literalFormat } from '../testValueFormatter'
import { formatTestValue as compactFormat } from '../../components/activities/feedback/feedbackTests'
import { formatTestValue as callFormat, reconstructFunctionCall } from '../../features/problems/functionCall'

const SAMPLES: unknown[] = [
  null, undefined, true, false, 0, -3, 2.5, '', 'hi', "it's", 'say "hi"', `both ' and "`,
  'tab\there', 'line\nbreak', 'é', [], [1, 2], ['a', 'b'], [true, null], [[1], [2, 3]],
  {}, { a: 1, b: 'x' },
]

describe('isPythonLanguage', () => {
  it('treats a missing language as Python', () => {
    expect(isPythonLanguage(undefined)).toBe(true)
    expect(isPythonLanguage(null)).toBe(true)
    expect(isPythonLanguage('')).toBe(true)
    expect(isPythonLanguage('python')).toBe(true)
  })

  it('does not treat other languages as Python', () => {
    expect(isPythonLanguage('java')).toBe(false)
    expect(isPythonLanguage('c')).toBe(false)
  })
})

describe('formatValue: Python', () => {
  it('literal style is the result panels\' Python rendering', () => {
    expect(formatValue(null, 'python')).toBe('None')
    expect(formatValue(true, 'python')).toBe('True')
    expect(formatValue('hi', 'python')).toBe("'hi'")
    expect(formatValue("it's", 'python')).toBe('"it\'s"')
    expect(formatValue([1, 'a', false], 'python')).toBe("[1, 'a', False]")
    expect(formatValue({ a: [1] }, 'python')).toBe("{'a': [1]}")
  })

  it('call style is the backend call text (json.dumps strings, repr otherwise)', () => {
    expect(formatValue('hi', 'python', 'call')).toBe('"hi"')
    expect(formatValue(['hi'], 'python', 'call')).toBe("['hi']")
    expect(formatValue('é', 'python', 'call')).toBe('"\\u00e9"')
  })

  it('compact style is the code feedback rows\' rendering', () => {
    expect(formatValue('hi', 'python', 'compact')).toBe('"hi"')
    expect(formatValue([1, 'a'], 'python', 'compact')).toBe('[1,"a"]')
    expect(formatValue(undefined, 'python', 'compact')).toBe('undefined')
  })

  it('answer style is JSON text with escaped strings', () => {
    expect(formatValue('a"é', 'python', 'answer')).toBe('"a\\"é"')
    expect(formatValue({ a: [1, 'b'] }, 'python', 'answer')).toBe('{"a":[1,"b"]}')
    expect(formatValue(undefined, 'python', 'answer')).toBe('undefined')
  })

  it('writes True, False and None in every style, at every depth', () => {
    for (const style of ['literal', 'call', 'compact', 'table', 'answer'] as const) {
      expect(formatValue(true, 'python', style)).toBe('True')
      expect(formatValue(false, 'python', style)).toBe('False')
      expect(formatValue(null, 'python', style)).toBe('None')
      expect(formatValue([[true], false, null], 'python', style).replace(/ /g, ''))
        .toBe('[[True],False,None]')
    }
    expect(formatValue({ a: true }, 'python', 'compact')).toBe('{"a":True}')
  })

  it('table style is the function call table\'s rendering', () => {
    expect(formatValue('hi', 'python', 'table')).toBe("'hi'")
    expect(formatValue([true, 'a'], 'python', 'table')).toBe("[True, 'a']")
  })

  it('a missing language gives the same output as python for every style', () => {
    for (const style of ['literal', 'call', 'compact', 'table'] as const) {
      for (const value of SAMPLES) {
        expect(formatValue(value, undefined, style)).toBe(formatValue(value, 'python', style))
        expect(formatValue(value, null, style)).toBe(formatValue(value, 'python', style))
      }
    }
  })

  it('the existing helpers still give their Python output when no language is passed', () => {
    for (const value of SAMPLES) {
      expect(literalFormat(value)).toBe(formatValue(value, 'python', 'literal'))
      expect(formatTestValueAsPython(value)).toBe(formatValue(value, 'python', 'literal'))
      expect(compactFormat(value)).toBe(formatValue(value, 'python', 'compact'))
      expect(callFormat(value)).toBe(formatValue(value, 'python', 'call'))
    }
  })
})

describe('formatValue: Java', () => {
  it('writes Java literals', () => {
    expect(formatValue(true, 'java')).toBe('true')
    expect(formatValue(false, 'java')).toBe('false')
    expect(formatValue(null, 'java')).toBe('null')
    expect(formatValue(42, 'java')).toBe('42')
    expect(formatValue(-0.5, 'java')).toBe('-0.5')
    expect(formatValue('hi', 'java')).toBe('"hi"')
  })

  it('escapes strings the way the backend does (JSON escapes)', () => {
    expect(formatValue('say "hi"\n', 'java')).toBe('"say \\"hi\\"\\n"')
    expect(formatValue('a\\b', 'java')).toBe('"a\\\\b"')
  })

  it.each(['java', 'c'])('shows letters as they are and invisible characters escaped in %s', (language) => {
    expect(formatValue('é नमस्ते 😀', language)).toBe('"é नमस्ते 😀"')
    expect(formatValue('a\u200bb\u00a0\x7f\x01', language)).toBe('"a\\u200bb\\u00a0\\u007f\\u0001"')
    expect(formatValue('\ud800', language)).toBe('"\\ud800"')
  })

  it('writes arrays as brace lists', () => {
    expect(formatValue([1, 2, 3], 'java')).toBe('{1, 2, 3}')
    expect(formatValue([], 'java')).toBe('{}')
    expect(formatValue(['a', 'b'], 'java')).toBe('{"a", "b"}')
    expect(formatValue([true, false], 'java')).toBe('{true, false}')
  })

  it('spells non-finite doubles as Java constants', () => {
    expect(formatValue(NaN, 'java')).toBe('Double.NaN')
    expect(formatValue(Infinity, 'java')).toBe('Double.POSITIVE_INFINITY')
    expect(formatValue(-Infinity, 'java')).toBe('Double.NEGATIVE_INFINITY')
  })

  it('ignores the Python style', () => {
    for (const style of ['literal', 'call', 'compact', 'table'] as const) {
      expect(formatValue(['x', true], 'java', style)).toBe('{"x", true}')
    }
  })
})

describe('formatValue: C', () => {
  it('writes C literals', () => {
    expect(formatValue(true, 'c')).toBe('true')
    expect(formatValue(null, 'c')).toBe('NULL')
    expect(formatValue(7, 'c')).toBe('7')
    expect(formatValue('x"y', 'c')).toBe('"x\\"y"')
    expect(formatValue([1.5, 2], 'c')).toBe('{1.5, 2}')
  })

  it('spells non-finite doubles as math.h macros', () => {
    expect(formatValue(NaN, 'c')).toBe('NAN')
    expect(formatValue(Infinity, 'c')).toBe('INFINITY')
    expect(formatValue(-Infinity, 'c')).toBe('-INFINITY')
  })
})

describe('formatCall', () => {
  it('Python matches the backend call text', () => {
    expect(formatCall('f', [1, 'a', [true]], 'python')).toBe('f(1, "a", [True])')
    expect(formatCall('f', [1, 'a'], undefined)).toBe('f(1, "a")')
  })

  it('Java and C write each argument as a literal, without C length arguments', () => {
    expect(formatCall('countEvens', [[1, 2, 4], 'a', false], 'java'))
      .toBe('countEvens({1, 2, 4}, "a", false)')
    expect(formatCall('count_evens', [[1, 2, 4], 'a', false], 'c'))
      .toBe('count_evens({1, 2, 4}, "a", false)')
  })

  it('handles missing and pre-formatted arguments the same in every language', () => {
    for (const language of ['python', 'java', 'c']) {
      expect(formatCall('f', undefined, language)).toBe('f(...)')
      expect(formatCall('f', null, language)).toBe('f(...)')
      expect(formatCall('f', '1, 2', language)).toBe('f(1, 2)')
    }
  })

  it('reconstructFunctionCall takes the language', () => {
    expect(reconstructFunctionCall('f', [true, 'x'])).toBe('f(True, "x")')
    expect(reconstructFunctionCall('f', [true, 'x'], 'java')).toBe('f(true, "x")')
    expect(reconstructFunctionCall('f', [[1], null], 'c')).toBe('f({1}, NULL)')
  })
})
