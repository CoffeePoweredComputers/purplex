/**
 * Structured signature form for problems in a language other than Python.
 *
 * Every problem stores its signature as a canonical Python `def` string in
 * `function_signature`, whatever its language. For Java and C the instructor
 * does not type that string: the editor shows a small form (function name,
 * typed parameters, return type) that reads and writes it, and shows the
 * signature as students will see it.
 *
 * The server is the authority: it checks the signature, the names and the
 * test values when the problem is saved (Language.check_problem). The rules
 * here mirror purplex/problems_app/languages/java.py and c.py so mistakes
 * show while typing; keep them in step with those modules. The rendering
 * mirrors their `render_signature` because the metadata endpoint does not
 * serve rendered signatures.
 */

import { useFunctionSignature } from '../composables/admin/useFunctionSignature'
import { commentLine, getLanguageInfo } from '../composables/useProgrammingLanguages'
import { formatCall, isPythonLanguage } from './valueFormat'

// ===== TYPES =====

export interface SignatureParam {
  name: string
  /** Canonical type (e.g. 'int', 'list[str]'), or '' when not chosen yet. */
  type: string
}

export interface SignatureFormState {
  name: string
  params: SignatureParam[]
  /** Canonical return type, or '' when not chosen yet. */
  returnType: string
}

/** Where a signature problem is, for showing it next to the right field. */
export type SignatureIssueTarget = 'name' | 'return' | { param: number }

export interface SignatureIssue {
  target: SignatureIssueTarget
  /** i18n key under admin.editors.signatureForm.errors */
  key: string
  params?: Record<string, string | number>
}

/** i18n key and parameters for a test value that does not fit a language. */
export interface ValueIssue {
  /** i18n key under admin.editors.testCasesValidation */
  key: string
  params?: Record<string, string | number>
}

// ===== LANGUAGE RULES (mirror the backend registry modules) =====

const IDENTIFIER_RE = /^[A-Za-z_][A-Za-z0-9_]*$/

/** languages/java.py JAVA_RESERVED */
const JAVA_RESERVED = new Set(`
  abstract assert boolean break byte case catch char class const continue
  default do double else enum extends final finally float for goto if
  implements import instanceof int interface long native new package private
  protected public return short static strictfp super switch synchronized
  this throw throws transient try void volatile while _ true false null
  var yield record sealed permits
`.split(/\s+/).filter(Boolean))

/** languages/c.py C_RESERVED */
const C_RESERVED = new Set(`
  auto break case char const continue default do double else enum extern
  float for goto if inline int long register restrict return short signed
  sizeof static struct switch typedef union unsigned void volatile while
  _Alignas _Alignof _Atomic _Bool _Complex _Generic _Imaginary _Noreturn
  _Static_assert _Thread_local bool true false NULL main
`.split(/\s+/).filter(Boolean))

const RESERVED_WORDS: Record<string, Set<string>> = {
  java: JAVA_RESERVED,
  c: C_RESERVED,
}

/** languages/literals.py JAVA_TYPE_NAMES */
const JAVA_TYPE_NAMES: Record<string, string> = {
  'int': 'int',
  'float': 'double',
  'bool': 'boolean',
  'str': 'String',
  'list[int]': 'int[]',
  'list[float]': 'double[]',
  'list[bool]': 'boolean[]',
  'list[str]': 'String[]',
}

/** languages/literals.py C_ELEMENT_TYPE_NAMES */
const C_ELEMENT_TYPE_NAMES: Record<string, string> = {
  'int': 'int',
  'float': 'double',
  'bool': 'bool',
  'str': 'const char*',
}

/** languages/c.py _RETURN_TYPE_NAMES (no list[str]: C cannot return one) */
const C_RETURN_TYPE_NAMES: Record<string, string> = {
  'int': 'int',
  'float': 'double',
  'bool': 'bool',
  'str': 'char*',
  'list[int]': 'int*',
  'list[float]': 'double*',
  'list[bool]': 'bool*',
}

/** Short names for the type dropdowns of a C signature. */
const C_TYPE_LABELS: Record<string, string> = {
  'int': 'int',
  'float': 'double',
  'bool': 'bool',
  'str': 'char*',
  'list[int]': 'int[]',
  'list[float]': 'double[]',
  'list[bool]': 'bool[]',
  'list[str]': 'char*[]',
}

const TYPE_LABELS: Record<string, Record<string, string>> = {
  java: JAVA_TYPE_NAMES,
  c: C_TYPE_LABELS,
}

/** Name of the length parameter C adds for a returned array (c.py OUT_LEN). */
const C_OUT_LEN = 'out_len'

const INT32_MIN = -2147483648
const INT32_MAX = 2147483647

// ===== TYPES AND NAMES =====

const PRIMITIVE_ALIASES: Record<string, string> = {
  int: 'int',
  integer: 'int',
  float: 'float',
  number: 'float',
  bool: 'bool',
  boolean: 'bool',
  str: 'str',
  string: 'str',
}

/**
 * Canonical form of a type hint ('int', 'list[str]', ...), accepting the
 * aliases the server accepts (languages/signature.py: Integer, List[str]...).
 * A hint that is not a portable type comes back trimmed but unchanged;
 * 'Any' and an empty hint come back as ''.
 */
export function normalizeSignatureType(raw: string | null | undefined): string {
  const text = (raw ?? '').trim()
  if (!text || text === 'Any') {
    return ''
  }
  const primitive = PRIMITIVE_ALIASES[text.toLowerCase()]
  if (primitive) {
    return primitive
  }
  const list = /^list\s*\[\s*(\w+)\s*\]$/i.exec(text)
  if (list) {
    const element = PRIMITIVE_ALIASES[list[1].toLowerCase()]
    if (element) {
      return `list[${element}]`
    }
  }
  return text
}

/** Whether `name` can name a function or parameter in `language`. */
export function isLanguageIdentifier(name: string, language: string): boolean {
  return IDENTIFIER_RE.test(name) && !RESERVED_WORDS[language]?.has(name)
}

/** Whether `name` is a reserved word in `language`. */
export function isReservedWord(name: string, language: string): boolean {
  return RESERVED_WORDS[language]?.has(name) ?? false
}

/** How `language` writes a canonical type, for dropdowns and labels. */
export function signatureTypeLabel(type: string, language: string): string {
  const canonical = normalizeSignatureType(type)
  return TYPE_LABELS[language]?.[canonical] ?? (canonical || type)
}

/**
 * Types a function in `language` may return, from the types the language
 * supports (the metadata's `signature_types`). C cannot return list[str].
 */
export function returnTypesFor(language: string, supported: readonly string[]): string[] {
  if (language === 'c') {
    return supported.filter(type => type in C_RETURN_TYPE_NAMES)
  }
  return [...supported]
}

// ===== DEF STRING <-> FORM =====

/** An empty form: no name, no parameters, no return type. */
export function emptySignatureForm(): SignatureFormState {
  return { name: '', params: [], returnType: '' }
}

/**
 * Read a canonical `def` string into the form, using the editor's signature
 * parser (useFunctionSignature). Types are normalized to their canonical
 * spelling; a signature that does not parse gives an empty form.
 */
export function parseDefSignature(signature: string | null | undefined): SignatureFormState {
  const text = (signature ?? '').trim()
  if (!text) {
    return emptySignatureForm()
  }
  const parser = useFunctionSignature()
  const name = parser.extractFunctionName(text)
  if (!name) {
    return emptySignatureForm()
  }
  parser.parse(text)
  return {
    name,
    params: parser.functionParameters.value.map(param => ({
      name: param.name,
      type: normalizeSignatureType(param.type),
    })),
    returnType: normalizeSignatureType(parser.returnType.value),
  }
}

/**
 * The canonical `def` string for the form, as stored in function_signature.
 * An entirely empty form gives ''.
 */
export function buildDefSignature(state: SignatureFormState): string {
  const name = state.name.trim()
  const returnType = state.returnType.trim()
  if (!name && state.params.length === 0 && !returnType) {
    return ''
  }
  const params = state.params
    .map(param => `${param.name.trim()}: ${param.type.trim() || 'Any'}`)
    .join(', ')
  return `def ${name}(${params}) -> ${returnType || 'Any'}:`
}

// ===== VALIDATION =====

/**
 * Problems with the form for `language`, in field order; empty when the
 * signature is complete and the server would accept it.
 *
 * @param supported - Types the language supports (metadata `signature_types`).
 */
export function validateSignatureForm(
  state: SignatureFormState,
  language: string,
  supported: readonly string[],
): SignatureIssue[] {
  const issues: SignatureIssue[] = []
  const name = state.name.trim()
  if (!name) {
    issues.push({ target: 'name', key: 'nameRequired' })
  } else if (isReservedWord(name, language)) {
    issues.push({ target: 'name', key: 'reservedName', params: { name } })
  } else if (!IDENTIFIER_RE.test(name)) {
    issues.push({ target: 'name', key: 'invalidName', params: { name } })
  }

  const seen = new Set<string>()
  state.params.forEach((param, index) => {
    const target = { param: index }
    const pname = param.name.trim()
    if (!pname) {
      issues.push({ target, key: 'paramNameRequired', params: { index: index + 1 } })
    } else if (isReservedWord(pname, language)) {
      issues.push({ target, key: 'reservedName', params: { name: pname } })
    } else if (!IDENTIFIER_RE.test(pname)) {
      issues.push({ target, key: 'invalidName', params: { name: pname } })
    } else if (seen.has(pname)) {
      issues.push({ target, key: 'duplicateParam', params: { name: pname } })
    }
    seen.add(pname)
    if (!param.type) {
      issues.push({ target, key: 'typeRequired', params: { name: pname || index + 1 } })
    } else if (!supported.includes(param.type)) {
      issues.push({ target, key: 'unsupportedType', params: { type: param.type } })
    }
  })

  const returnType = state.returnType
  if (!returnType) {
    issues.push({ target: 'return', key: 'returnRequired' })
  } else if (!supported.includes(returnType)) {
    issues.push({ target: 'return', key: 'unsupportedType', params: { type: returnType } })
  } else if (!returnTypesFor(language, supported).includes(returnType)) {
    issues.push({ target: 'return', key: 'unsupportedReturn', params: { type: returnType } })
  }

  if (language === 'c') {
    // C adds `xs_len` after each array parameter and `out_len` for a returned
    // array; a parameter with one of those names would collide.
    const generated = state.params
      .filter(param => param.type.startsWith('list['))
      .map(param => `${param.name.trim()}_len`)
    if (returnType.startsWith('list[')) {
      generated.push(C_OUT_LEN)
    }
    state.params.forEach((param, index) => {
      if (generated.includes(param.name.trim())) {
        issues.push({
          target: { param: index },
          key: 'lengthCollision',
          params: { name: param.name.trim() },
        })
      }
    })
  }
  return issues
}

// ===== RENDERING =====

/**
 * The signature as students see it in `language`, or null when it cannot be
 * rendered (incomplete or invalid form, or a language without a rendering).
 * Mirrors render_signature in languages/java.py and languages/c.py.
 */
export function renderSignature(
  state: SignatureFormState,
  language: string,
  supported: readonly string[],
): string | null {
  if (validateSignatureForm(state, language, supported).length > 0) {
    return null
  }
  const name = state.name.trim()
  if (language === 'java') {
    const params = state.params
      .map(param => `${JAVA_TYPE_NAMES[param.type]} ${param.name.trim()}`)
      .join(', ')
    return `public static ${JAVA_TYPE_NAMES[state.returnType]} ${name}(${params})`
  }
  if (language === 'c') {
    const parts = state.params.map(param => {
      const pname = param.name.trim()
      const element = /^list\[(\w+)\]$/.exec(param.type)?.[1]
      if (!element) {
        return `${C_ELEMENT_TYPE_NAMES[param.type]} ${pname}`
      }
      if (element === 'str') {
        return `const char** ${pname}, int ${pname}_len`
      }
      return `const ${C_ELEMENT_TYPE_NAMES[element]}* ${pname}, int ${pname}_len`
    })
    if (state.returnType.startsWith('list[')) {
      parts.push(`int* ${C_OUT_LEN}`)
    }
    return `${C_RETURN_TYPE_NAMES[state.returnType]} ${name}(${parts.join(', ') || 'void'})`
  }
  return null
}

function renderDefSignature(
  signature: string | null | undefined,
  language: string,
): string | null {
  const supported = getLanguageInfo(language)?.signature_types ?? []
  return renderSignature(parseDefSignature(signature), language, supported)
}

/**
 * A stored signature as the problem's language writes it: unchanged for
 * Python, and for a signature that cannot be rendered.
 */
export function signatureForDisplay(signature: string, language?: string | null): string {
  if (isPythonLanguage(language)) {
    return signature
  }
  return renderDefSignature(signature, language as string) ?? signature
}

/**
 * One parameter as the problem's language declares it: `xs: list[int]` in
 * Python, `int[] xs` in Java, `int xs[]` in C. Only the name when the
 * signature declares no type.
 */
export function parameterForDisplay(param: SignatureParam, language?: string | null): string {
  if (!param.type) {
    return param.name
  }
  if (isPythonLanguage(language)) {
    return `${param.name}: ${param.type}`
  }
  const label = signatureTypeLabel(param.type, language as string)
  return language === 'c' && label.endsWith('[]')
    ? `${label.slice(0, -2)} ${param.name}[]`
    : `${label} ${param.name}`
}

/**
 * A call with the arguments of an input object ({name: value}), in signature
 * order: `f({1, 2}, true)`. Java and C have no keyword arguments, so names
 * are not shown.
 */
export function callForDisplay(
  input: Record<string, unknown>,
  signature: string,
  language?: string | null,
): string {
  const { name, params } = parseDefSignature(signature)
  const inOrder = params.length > 0 && params.every(param => param.name in input)
  const values = inOrder ? params.map(param => input[param.name]) : Object.values(input)
  return formatCall(name || 'f', values, language)
}

/**
 * A starter function for a language other than Python: the rendered signature
 * and a body with `comment`. '' for Python, and while the signature cannot be
 * rendered.
 */
export function starterFunction(
  signature: string | null | undefined,
  language: string | null | undefined,
  comment: string,
): string {
  if (isPythonLanguage(language)) {
    return ''
  }
  const rendered = renderDefSignature(signature, language as string)
  return rendered ? `${rendered} {\n    ${commentLine(language, comment)}\n}` : ''
}

// ===== TEST VALUES =====

const PLACEHOLDERS: Record<string, string> = {
  'int': '42',
  'float': '3.14',
  'bool': 'true',
  'str': '"hello"',
  'list[int]': '[1, 2, 3]',
  'list[float]': '[1.5, 2.0]',
  'list[bool]': '[true, false]',
  'list[str]': '["a", "b"]',
}

/** Placeholder for a test value of a canonical type in a typed language. */
export function valuePlaceholder(type: string): string {
  return PLACEHOLDERS[normalizeSignatureType(type)] ?? 'value'
}

/** Whether a number is an int of the compiled languages (32 bits). */
export function fitsInt32(value: number): boolean {
  return Number.isInteger(value) && value >= INT32_MIN && value <= INT32_MAX
}

function intIssue(value: number, language: string, label: string): ValueIssue | null {
  if (!fitsInt32(value)) {
    return {
      key: 'intRange',
      params: { language: label, value: String(value), type: signatureTypeLabel('int', language) },
    }
  }
  return null
}

/**
 * Whether a converted test value fits `language`'s rules for a canonical
 * type: no null, 32-bit ints, one-dimensional arrays. Shape and element
 * types are checked elsewhere (typeSystem); this adds the language's limits.
 *
 * @param label - The language's display name, for the message.
 * @returns The first problem found, or null.
 */
export function languageValueIssue(
  value: unknown,
  type: string,
  language: string,
  label: string,
): ValueIssue | null {
  const canonical = normalizeSignatureType(type)
  if (value === null || value === undefined) {
    return { key: 'noNull', params: { language: label } }
  }
  if (canonical === 'int' && typeof value === 'number') {
    return intIssue(value, language, label)
  }
  if (canonical.startsWith('list[') && Array.isArray(value)) {
    const element = canonical.slice(5, -1)
    for (const item of value) {
      if (item === null || item === undefined) {
        return { key: 'noNull', params: { language: label } }
      }
      if (Array.isArray(item)) {
        return { key: 'nestedArray', params: { language: label } }
      }
      if (element === 'int' && typeof item === 'number') {
        const issue = intIssue(item, language, label)
        if (issue) {
          return issue
        }
      }
    }
  }
  return null
}

/**
 * Split server validation messages for test cases ("Test 2, parameter xs:
 * ...") by the test they name. Indices are zero-based.
 *
 * @returns Messages per test index, and the messages that name no test.
 */
export function groupTestCaseMessages(messages: readonly string[]): {
  byIndex: Record<number, string[]>
  unmatched: string[]
} {
  const byIndex: Record<number, string[]> = {}
  const unmatched: string[] = []
  for (const message of messages) {
    const match = /^Test (\d+)\b/.exec(message)
    if (match) {
      const index = Number(match[1]) - 1
      ;(byIndex[index] ??= []).push(message)
    } else {
      unmatched.push(message)
    }
  }
  return { byIndex, unmatched }
}
