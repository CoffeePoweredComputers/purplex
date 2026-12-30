import axios from 'axios'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import {
  buildDefSignature,
  groupTestCaseMessages,
  headerFor,
  headerMatches,
  isLanguageIdentifier,
  isStub,
  languageValueIssue,
  normalizeSignatureType,
  parseDefSignature,
  renderSignature,
  returnTypesFor,
  type SignatureFormState,
  signatureTypeLabel,
  stubFor,
  updateHeader,
  validateSignatureForm,
} from '../signatureForm'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../composables/useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../test/languageMetadata'

beforeAll(async () => {
  vi.spyOn(axios, 'get').mockResolvedValue({ data: LANGUAGE_METADATA })
  await loadProgrammingLanguages()
})

afterAll(() => {
  resetProgrammingLanguagesCache()
  vi.restoreAllMocks()
})

const PORTABLE = [
  'int', 'float', 'bool', 'str',
  'list[int]', 'list[float]', 'list[bool]', 'list[str]',
]

function form(
  name: string,
  params: Array<[string, string]>,
  returnType: string,
): SignatureFormState {
  return { name, params: params.map(([n, type]) => ({ name: n, type })), returnType }
}

function issueKeys(state: SignatureFormState, language: string): string[] {
  return validateSignatureForm(state, language, PORTABLE).map(issue => issue.key)
}

describe('signature form: def string round trip', () => {
  it.each(PORTABLE)('keeps a parameter and a return of type %s', (type) => {
    const state = form('f', [['x', type]], type)
    const def = buildDefSignature(state)
    expect(def).toBe(`def f(x: ${type}) -> ${type}:`)
    expect(parseDefSignature(def)).toEqual(state)
  })

  it('keeps several parameters in order', () => {
    const state = form('countEvens', [['nums', 'list[int]'], ['limit', 'int'], ['tag', 'str']], 'bool')
    expect(parseDefSignature(buildDefSignature(state))).toEqual(state)
  })

  it('keeps a function with no parameters', () => {
    const state = form('answer', [], 'int')
    expect(buildDefSignature(state)).toBe('def answer() -> int:')
    expect(parseDefSignature('def answer() -> int:')).toEqual(state)
  })

  it('normalizes the aliases the server accepts', () => {
    expect(parseDefSignature('def f(a: Integer, b: List[str], c: boolean) -> Number:')).toEqual(
      form('f', [['a', 'int'], ['b', 'list[str]'], ['c', 'bool']], 'float'),
    )
    expect(normalizeSignatureType('Any')).toBe('')
    expect(normalizeSignatureType('dict[str, int]')).toBe('dict[str, int]')
  })

  it('reads a stored signature without the trailing colon', () => {
    // The server accepts and stores these (the seed commands write them).
    expect(parseDefSignature('def isSorted(nums: list[int]) -> bool')).toEqual(
      form('isSorted', [['nums', 'list[int]']], 'bool'),
    )
    expect(parseDefSignature('def funcD(nums: list[int], limit: int) -> int  ')).toEqual(
      form('funcD', [['nums', 'list[int]'], ['limit', 'int']], 'int'),
    )
    expect(parseDefSignature('def f(a, b)')).toEqual(form('f', [['a', ''], ['b', '']], ''))
  })

  it('reads a missing return type and untyped parameters as not chosen', () => {
    expect(parseDefSignature('def f(a, b):')).toEqual(form('f', [['a', ''], ['b', '']], ''))
  })

  it('gives an empty form for an empty or unparsable signature, and back', () => {
    const empty = form('', [], '')
    expect(parseDefSignature('')).toEqual(empty)
    expect(parseDefSignature('not a signature')).toEqual(empty)
    expect(buildDefSignature(empty)).toBe('')
  })
})

describe('signature form: names', () => {
  it('accepts plain identifiers in Java and C', () => {
    for (const language of ['java', 'c']) {
      expect(issueKeys(form('count_evens2', [['_xs', 'list[int]']], 'int'), language)).toEqual([])
      expect(isLanguageIdentifier('countEvens', language)).toBe(true)
    }
  })

  it('rejects names that are not identifiers', () => {
    for (const bad of ['2fast', 'has space', 'dash-name', 'naïve', 'a.b']) {
      expect(issueKeys(form(bad, [], 'int'), 'java')).toEqual(['invalidName'])
      expect(issueKeys(form('f', [[bad, 'int']], 'int'), 'c')).toEqual(['invalidName'])
    }
  })

  it('requires a function name and parameter names', () => {
    expect(issueKeys(form('', [['', 'int']], 'int'), 'java')).toEqual([
      'nameRequired', 'paramNameRequired',
    ])
  })

  it('rejects Java keywords and literals, but not C-only ones', () => {
    for (const word of ['class', 'int', 'static', 'null', 'true', 'var', 'record', '_']) {
      expect(issueKeys(form(word, [], 'int'), 'java')).toEqual(['reservedName'])
      expect(isLanguageIdentifier(word, 'java')).toBe(false)
    }
    expect(issueKeys(form('main', [['unsigned', 'int']], 'int'), 'java')).toEqual([])
  })

  it('rejects C keywords, bool/true/false/NULL and main, but not Java-only ones', () => {
    for (const word of ['int', 'struct', 'sizeof', 'bool', 'NULL', 'main', '_Bool']) {
      expect(issueKeys(form(word, [], 'int'), 'c')).toEqual(['reservedName'])
    }
    expect(issueKeys(form('f', [['unsigned', 'int']], 'int'), 'c')).toEqual(['reservedName'])
    expect(issueKeys(form('record', [['String', 'int']], 'int'), 'c')).toEqual([])
  })

  it('rejects duplicate parameter names', () => {
    expect(issueKeys(form('f', [['x', 'int'], ['x', 'str']], 'int'), 'java')).toEqual([
      'duplicateParam',
    ])
  })
})

describe('signature form: types', () => {
  it('requires parameter and return types', () => {
    expect(issueKeys(form('f', [['x', '']], ''), 'java')).toEqual(['typeRequired', 'returnRequired'])
  })

  it('rejects types the language does not support', () => {
    expect(issueKeys(form('f', [['d', 'dict[str, int]']], 'list'), 'java')).toEqual([
      'unsupportedType', 'unsupportedType',
    ])
  })

  it('takes a type Python already declares, but not a missing one', () => {
    expect(issueKeys(form('f', [['d', 'dict[str, int]']], 'Optional[int]'), 'python')).toEqual([])
    expect(issueKeys(form('f', [['d', '']], ''), 'python')).toEqual(['typeRequired', 'returnRequired'])
  })

  it('does not let C return a list of strings', () => {
    expect(returnTypesFor('c', PORTABLE)).not.toContain('list[str]')
    expect(returnTypesFor('java', PORTABLE)).toEqual(PORTABLE)
    expect(issueKeys(form('f', [['xs', 'list[str]']], 'list[str]'), 'c')).toEqual([
      'unsupportedReturn',
    ])
    expect(issueKeys(form('f', [['xs', 'list[str]']], 'list[str]'), 'java')).toEqual([])
  })

  it('rejects C parameters named like the generated length parameters', () => {
    expect(issueKeys(form('f', [['xs', 'list[int]'], ['xs_len', 'int']], 'int'), 'c')).toEqual([
      'lengthCollision',
    ])
    expect(issueKeys(form('f', [['out_len', 'int']], 'list[int]'), 'c')).toEqual([
      'lengthCollision',
    ])
    expect(issueKeys(form('f', [['out_len', 'int']], 'int'), 'c')).toEqual([])
    expect(issueKeys(form('f', [['xs', 'list[int]'], ['xs_len', 'int']], 'int'), 'java')).toEqual([])
  })

  it('labels types the way each language writes them', () => {
    expect(signatureTypeLabel('list[str]', 'java')).toBe('String[]')
    expect(signatureTypeLabel('float', 'java')).toBe('double')
    expect(signatureTypeLabel('bool', 'c')).toBe('bool')
    expect(signatureTypeLabel('list[float]', 'c')).toBe('double[]')
    expect(signatureTypeLabel('list[int]', 'python')).toBe('list[int]')
  })
})

describe('signature form: rendering', () => {
  it('renders a Java signature as a public static method', () => {
    const state = form('countEvens', [['nums', 'list[int]'], ['label', 'str'], ['ok', 'bool']], 'list[float]')
    expect(renderSignature(state, 'java', PORTABLE)).toBe(
      'public static double[] countEvens(int[] nums, String label, boolean ok)',
    )
  })

  it('renders a C signature with length parameters and malloc returns', () => {
    expect(renderSignature(form('f', [['xs', 'list[int]'], ['ws', 'list[str]'], ['s', 'str']], 'list[bool]'), 'c', PORTABLE)).toBe(
      'bool* f(const int* xs, int xs_len, const char** ws, int ws_len, const char* s, int* out_len)',
    )
    expect(renderSignature(form('g', [], 'str'), 'c', PORTABLE)).toBe('char* g(void)')
    expect(renderSignature(form('h', [['x', 'float']], 'float'), 'c', PORTABLE)).toBe('double h(double x)')
  })

  it('renders a Python signature as a def line', () => {
    expect(renderSignature(form('f', [['xs', 'list[int]'], ['t', 'tuple']], 'dict'), 'python', PORTABLE))
      .toBe('def f(xs: list[int], t: tuple) -> dict:')
  })

  it('renders nothing for an invalid form or an unknown language', () => {
    expect(renderSignature(form('class', [], 'int'), 'java', PORTABLE)).toBeNull()
    expect(renderSignature(form('class', [], 'int'), 'python', PORTABLE)).toBeNull()
    expect(renderSignature(form('f', [], 'int'), 'rust', PORTABLE)).toBeNull()
  })
})

describe("the reference's first line", () => {
  const SIGNATURE = 'def f(xs: List[int], n: int = 3) -> int'

  it('starts a Python stub with the types as stored', () => {
    expect(headerFor(SIGNATURE, 'python')).toBe('def f(xs: List[int], n: int = 3) -> int:')
    expect(stubFor('f(x) -> int', 'python', 'here')).toBe('def f(x) -> int:\n    # here\n    pass')
    expect(stubFor('', 'python', 'here')).toBe('')
  })

  it('starts a Java or C stub with the rendered signature', () => {
    expect(stubFor('def f(xs: list[int]) -> int:', 'java', 'here'))
      .toBe('public static int f(int[] xs) {\n    // here\n}')
    expect(stubFor('def f(xs: list[int]) -> int:', 'c', 'here'))
      .toBe('int f(const int* xs, int xs_len) {\n    // here\n}')
  })

  it.each(['python', 'java', 'c'])('knows its own stub in %s, until there is a body', (language) => {
    const signature = 'def f(xs: list[int]) -> int:'
    const stub = stubFor(signature, language, 'escribe aquí')
    expect(isStub(stub, signature, language)).toBe(true)
    expect(isStub(`${stub}\n\n`, signature, language)).toBe(true)
    const written = language === 'python'
      ? stub.replace('pass', 'return 1') : stub.replace('// escribe aquí', 'return 1;')
    expect(isStub(written, signature, language)).toBe(false)
    expect(isStub('', '', language)).toBe(false)
  })

  it.each([
    ['python', 'def f(xs, n):\n    return n', true],
    ['python', 'import re\n\ndef f(xs: list, n=3) -> int:\n    return n', true],
    ['python', 'def f(xs):\n    return 1', false],
    ['python', 'def g(xs, n):\n    return f(xs, n)', false],
    ['python', '', false],
    ['java', 'public static int f(int[] xs, int n) {\n}', true],
    ['java', 'static int f(final int[] xs,\n    int n) {\n}', true],
    ['java', 'public static int f(int[] ys, int n) {\n}', false],
    ['java', '// f(xs, n)\nint g() { return 1; }', false],
    ['c', 'int f(const int xs[], int xs_len, int n) {\n}', true],
    ['c', 'int f(const int *xs, int n) {\n}', false],
  ])('compares the names in %s: %j', (language, code, expected) => {
    expect(headerMatches(code, SIGNATURE, language)).toBe(expected)
  })

  it('has nothing to compare without a signature', () => {
    expect(headerMatches('def f(): pass', '', 'python')).toBeNull()
    expect(headerMatches('int f() {}', 'def f(x) -> int', 'java')).toBeNull()
  })

  it('replaces only the header', () => {
    expect(updateHeader('import re\n\ndef old(a) -> int:  # note\n    return 1\n', SIGNATURE, 'python'))
      .toBe('import re\n\ndef f(xs: List[int], n: int = 3) -> int:  # note\n    return 1\n')
    expect(updateHeader('int g(void) {\n    return 1;\n}\n', 'def g(n: int) -> int:', 'c'))
      .toBe('int g(int n) {\n    return 1;\n}\n')
    expect(updateHeader('no function here', SIGNATURE, 'python')).toBe('no function here')
  })

  it('keeps the indentation of the header', () => {
    expect(updateHeader('class S:\n    def f(a):\n        return a\n', 'def f(a, b):', 'python'))
      .toBe('class S:\n    def f(a, b):\n        return a\n')
    expect(updateHeader('  public static int g(int a) {\n  }\n', 'def g(b: int) -> int:', 'java'))
      .toBe('  public static int g(int b) {\n  }\n')
  })

  it.each(['*', 'f[', 'a+b', '\\', '[A-Za-z_]\\w*'])('takes the name %j literally', (name) => {
    const signature = `def ${name}(x: int) -> int:`
    expect(headerMatches('def g(x):\n    return x', signature, 'python')).toBe(false)
    expect(updateHeader('def g(x):\n    return x', signature, 'python'))
      .toBe(`${signature}\n    return x`)
  })

  it('writes no header without a name', () => {
    expect(updateHeader('def g(x):\n    return x', 'def (x: int) -> int:', 'python'))
      .toBe('def g(x):\n    return x')
  })

  it('does not take a call after return for a definition', () => {
    const code = 'static int helper(int a) {\n    return f(a);\n}\npublic static int f(int x) {\n    return x;\n}\n'
    expect(headerMatches(code, 'def f(x: int) -> int:', 'java')).toBe(true)
  })
})

describe('test values against a language', () => {
  it('accepts values that fit', () => {
    expect(languageValueIssue(2147483647, 'int', 'java', 'Java')).toBeNull()
    expect(languageValueIssue(-2147483648, 'int', 'c', 'C')).toBeNull()
    expect(languageValueIssue([1, 2], 'list[int]', 'java', 'Java')).toBeNull()
    expect(languageValueIssue(['a'], 'list[str]', 'java', 'Java')).toBeNull()
    expect(languageValueIssue(1e300, 'float', 'java', 'Java')).toBeNull()
  })

  it('rejects ints outside 32 bits', () => {
    expect(languageValueIssue(2147483648, 'int', 'java', 'Java')?.key).toBe('intRange')
    expect(languageValueIssue([1, -2147483649], 'list[int]', 'c', 'C')?.key).toBe('intRange')
  })

  it('rejects null and nested arrays', () => {
    expect(languageValueIssue(null, 'str', 'java', 'Java')?.key).toBe('noNull')
    expect(languageValueIssue([1, null], 'list[int]', 'c', 'C')?.key).toBe('noNull')
    expect(languageValueIssue([[1], [2]], 'list[int]', 'java', 'Java')?.key).toBe('nestedArray')
  })
})

describe('server test case messages', () => {
  it('groups messages by the test they name', () => {
    expect(groupTestCaseMessages([
      'Test 2, parameter xs: 3000000000 does not fit in a Java int',
      'Test 1, expected output: expected a bool',
      'Test 2, expected output: expected an int',
      'Too many tests',
    ])).toEqual({
      byIndex: {
        0: ['Test 1, expected output: expected a bool'],
        1: [
          'Test 2, parameter xs: 3000000000 does not fit in a Java int',
          'Test 2, expected output: expected an int',
        ],
      },
      unmatched: ['Too many tests'],
    })
  })
})
