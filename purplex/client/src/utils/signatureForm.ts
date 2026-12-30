/**
 * Structured signature form of the problem editor, and how a signature is
 * written in each programming language.
 *
 * Every problem stores its signature as a canonical Python `def` string in
 * `function_signature`, whatever its language. The author does not type that
 * string: the editor shows a small form (function name, typed parameters,
 * return type) that reads and writes it, and shows the signature as students
 * will see it.
 *
 * What a language writes (headers, type names, reserved words, starter code)
 * comes from the server: `authoring` in GET /api/programming-languages/. The
 * server also checks the signature, the names and the test values when the
 * problem is saved (Language.check_problem); the rules here only make
 * mistakes show while typing.
 */

import {
  DEFAULT_PROGRAMMING_LANGUAGE,
  getLanguageInfo,
} from '../composables/useProgrammingLanguages'
import type { LanguageAuthoring } from '../types'
import { closingParen, parseSignatureText, splitTopLevel } from './signatureText'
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

// ===== LANGUAGE RULES =====

const IDENTIFIER_RE = /^[A-Za-z_][A-Za-z0-9_]*$/

/** Name of the length parameter C adds for a returned array (c.py OUT_LEN). */
const C_OUT_LEN = 'out_len'

const INT32_MIN = -2147483648
const INT32_MAX = 2147483647

// ===== TYPES AND NAMES =====

function signatureRules(language: string): LanguageAuthoring['signature'] | null {
  return getLanguageInfo(language)?.authoring?.signature ?? null
}

/**
 * Fill a served template: only the named tokens are replaced, every other
 * brace is code.
 */
function fillTemplate(template: string, values: Record<string, string>): string {
  return template.replace(/\{(\w+)\}/g, (token, name: string) => values[name] ?? token)
}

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

/**
 * The type a stored signature declares, or '' when it declares none. Any is a
 * type of Python only: a typed language still needs one chosen.
 */
export function chosenType(annotation: string, language: string): string {
  return isPythonLanguage(language) && annotation.trim() === 'Any'
    ? 'Any'
    : normalizeSignatureType(annotation)
}

/** Whether `name` can name a function or parameter in `language`. */
export function isLanguageIdentifier(name: string, language: string): boolean {
  return IDENTIFIER_RE.test(name) && !isReservedWord(name, language)
}

/** Whether `name` is a reserved word in `language`. */
export function isReservedWord(name: string, language: string): boolean {
  return signatureRules(language)?.reserved_words.includes(name) ?? false
}

/** How `language` writes a canonical type, for dropdowns and labels. */
export function signatureTypeLabel(type: string, language: string): string {
  const canonical = normalizeSignatureType(type)
  return signatureRules(language)?.type_labels[canonical] ?? (canonical || type)
}

/**
 * Types a function in `language` may return, from the types the language
 * supports (the metadata's `signature_types`). C cannot return list[str].
 */
export function returnTypesFor(language: string, supported: readonly string[]): string[] {
  const returns = signatureRules(language)?.returns
  return supported.filter(type => !returns || type in returns)
}

// ===== DEF STRING <-> FORM =====

/** An empty form: no name, no parameters, no return type. */
export function emptySignatureForm(): SignatureFormState {
  return { name: '', params: [], returnType: '' }
}

/**
 * Read a canonical `def` string into the form. Types are normalized to their
 * canonical spelling and defaults are left out; text that is not a signature
 * gives an empty form.
 */
export function parseDefSignature(signature: string | null | undefined): SignatureFormState {
  const parsed = parseSignatureText(signature)
  if (!parsed) {
    return emptySignatureForm()
  }
  return {
    name: parsed.name,
    params: parsed.params.map(param => ({
      name: param.name,
      type: normalizeSignatureType(param.annotation),
    })),
    returnType: normalizeSignatureType(parsed.returns),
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
 * Python also accepts a type outside `supported`: the form only offers it for
 * a problem that already declares it.
 *
 * @param supported - Types the language supports (metadata `signature_types`).
 */
export function validateSignatureForm(
  state: SignatureFormState,
  language: string,
  supported: readonly string[],
): SignatureIssue[] {
  const issues: SignatureIssue[] = []
  const accepts = (type: string): boolean =>
    language === DEFAULT_PROGRAMMING_LANGUAGE || supported.includes(type)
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
    } else if (!accepts(param.type)) {
      issues.push({ target, key: 'unsupportedType', params: { type: param.type } })
    }
  })

  const returnType = state.returnType
  if (!returnType) {
    issues.push({ target: 'return', key: 'returnRequired' })
  } else if (!accepts(returnType)) {
    issues.push({ target: 'return', key: 'unsupportedType', params: { type: returnType } })
  } else if (supported.includes(returnType) && !returnTypesFor(language, supported).includes(returnType)) {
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
 * rendered: an incomplete or invalid form, a type the language does not
 * write, or a language without authoring data.
 */
export function renderSignature(
  state: SignatureFormState,
  language: string,
  supported: readonly string[],
): string | null {
  const rules = signatureRules(language)
  if (!rules || validateSignatureForm(state, language, supported).length > 0) {
    return null
  }
  const returns = rules.returns[state.returnType]
  const templates = state.params.map(param => rules.params[param.type])
  if (returns === undefined || templates.includes(undefined as unknown as string)) {
    return null
  }
  const params = templates.map((template, i) =>
    fillTemplate(template, { name: state.params[i].name.trim() })
  )
  if (rules.returned_list_param && state.returnType.startsWith('list[')) {
    params.push(rules.returned_list_param)
  }
  return fillTemplate(rules.header, {
    name: state.name.trim(),
    params: params.join(', ') || rules.no_params,
    returns,
  })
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

/** A function with `header` and a body that only holds `comment`. */
function starterCode(header: string, language: string, comment: string): string {
  const stub = getLanguageInfo(language)?.authoring?.stub
  return stub ? fillTemplate(stub, { signature: header, comment }) : ''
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
  const header = renderDefSignature(signature, language as string)
  return header ? starterCode(header, language as string, comment) : ''
}

// ===== THE REFERENCE'S FIRST LINE =====

/**
 * The function header an author's code should start with: the rendered
 * signature, or for Python the stored one with `def` and a final colon, so
 * its types stay as written. null while the signature is incomplete.
 */
export function headerFor(
  signature: string | null | undefined,
  language: string | null | undefined,
): string | null {
  if (!isPythonLanguage(language)) {
    return renderDefSignature(signature, language as string)
  }
  const parsed = parseSignatureText(signature)
  if (!parsed || parsed.params.some(param => !param.name || param.tail.trim() === ':')) {
    return null
  }
  const params = parsed.params.map(param => `${param.name}${param.tail}`).join(', ')
  return `def ${parsed.name}(${params})${parsed.returnText.trimEnd()}:`
}

/** The stub "Insert stub" writes, in any language; '' without a signature. */
export function stubFor(
  signature: string | null | undefined,
  language: string,
  comment: string,
): string {
  const header = headerFor(signature, language)
  return header ? starterCode(header, language, comment) : ''
}

/**
 * Whether code is still the stub: its first line and a body that does nothing.
 * Comments do not count, so a stub in another interface language is one too.
 */
export function isStub(
  code: string,
  signature: string | null | undefined,
  language: string,
): boolean {
  const withoutComments = (text: string) => text.split('\n')
    .map(line => line.trimEnd())
    .filter(line => !/^\s*(#|\/\/|$)/.test(line))
    .join('\n')
  const stub = stubFor(signature, language, '')
  return stub !== '' && withoutComments(code) === withoutComments(stub)
}

interface CodeHeader {
  /** Parameter names, in order. */
  params: string[]
  /** Where the header is in the code: [start, end), without its indentation. */
  start: number
  end: number
}

/** `text` to be matched literally in a regular expression. */
function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/**
 * Find the header of function `name` in code, or of the first function when
 * `name` is null, and the names it declares.
 */
function findHeader(code: string, name: string | null, language: string): CodeHeader | null {
  const python = isPythonLanguage(language)
  const called = name === null ? '[A-Za-z_]\\w*' : escapeRegExp(name)
  const pattern = python
    ? new RegExp(`^([ \\t]*(?:async[ \\t]+)?)def[ \\t]+${called}\\s*\\(`, 'm')
    // A definition starts its line with a type; a call or a comment does not
    : new RegExp(
      `^([ \\t]*)(?!(?:return|else)\\b)[A-Za-z_][\\w \\t*<>\\[\\]]*[\\s*]${called}\\s*\\(`,
      'm',
    )
  const match = pattern.exec(code)
  if (!match) {
    return null
  }
  const open = match.index + match[0].length - 1
  const close = closingParen(code, open)
  if (close === -1) {
    return null
  }
  const parts = splitTopLevel(code.slice(open + 1, close)).map(part => part.trim())
  const params = python
    ? parts.filter(Boolean).map(part => part.split(/[:=]/)[0].trim())
    : parts.filter(part => part && part !== 'void')
      .map(part => /([A-Za-z_]\w*)\s*(?:\[\s*\])*$/.exec(part)?.[1] ?? '')
  let end = close + 1
  if (python) {
    end += splitTopLevel(code.slice(end), ':')[0].length + 1
  }
  // What is before the header on its line (indentation, `async`) is kept
  return { params, start: match.index + match[1].length, end }
}

/**
 * Whether the code's function header declares the signature's name and
 * parameters. null while there is no signature to compare with. Python types
 * are not compared: a reference often leaves them out.
 */
export function headerMatches(
  code: string,
  signature: string | null | undefined,
  language: string,
): boolean | null {
  const header = headerFor(signature, language)
  const { name } = parseDefSignature(signature)
  if (!header || !name) {
    return null
  }
  const wanted = findHeader(header, name, language)
  const found = findHeader(code, name, language)
  return !!wanted && !!found && wanted.params.join() === found.params.join()
}

/**
 * The code with its function header replaced by the signature's. The header is
 * the one of the signature's function, or else of the first function.
 */
export function updateHeader(
  code: string,
  signature: string | null | undefined,
  language: string,
): string {
  const header = headerFor(signature, language)
  const { name } = parseDefSignature(signature)
  if (!header || !name) {
    return code
  }
  const found = findHeader(code, name, language) ?? findHeader(code, null, language)
  if (!found) {
    return code
  }
  return code.slice(0, found.start) + header + code.slice(found.end)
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
