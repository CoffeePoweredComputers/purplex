/**
 * Reading a stored function signature: a Python `def` string, whatever the
 * problem's language. Mirrors purplex/problems_app/languages/signature.py:
 * brackets and quotes are respected, `def`, the final colon, types and
 * defaults are optional, and the text may span lines.
 *
 * Every part keeps the text it was read from, so a signature can be rebuilt
 * with one part changed and the types and defaults of the rest as the author
 * wrote them. Pure functions.
 */

const OPENERS: Record<string, string> = { '(': ')', '[': ']', '{': '}' }
const CLOSERS = new Set([')', ']', '}'])

/**
 * Split text on a separator (default a comma) that is not nested in (), [], {}
 * or inside a quoted string. Mirrors _split_top_level in languages/signature.py.
 *
 * Parts are returned untrimmed; a backslash escapes the next character inside
 * quotes, and an unbalanced closer never takes the depth below zero.
 */
export function splitTopLevel(text: string, sep = ','): string[] {
  const parts: string[] = []
  let depth = 0
  let quote: string | null = null
  let current = ''
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    current += ch
    if (quote) {
      if (ch === '\\' && i + 1 < text.length) {
        current += text[++i]
      } else if (ch === quote) {
        quote = null
      }
      continue
    }
    if (ch === '"' || ch === "'") {
      quote = ch
    } else if (ch in OPENERS) {
      depth++
    } else if (CLOSERS.has(ch)) {
      depth = Math.max(depth - 1, 0)
    } else if (ch === sep && depth === 0) {
      parts.push(current.slice(0, -1))
      current = ''
    }
  }
  parts.push(current)
  return parts
}

/**
 * Index of the `)` that closes the `(` at `open`, skipping nested brackets and
 * quoted text; -1 when there is none (mirrors _extract_params_str).
 */
export function closingParen(text: string, open: number): number {
  let depth = 0
  let quote: string | null = null
  for (let i = open; i < text.length; i++) {
    const ch = text[i]
    if (quote) {
      if (ch === '\\') {
        i++
      } else if (ch === quote) {
        quote = null
      }
    } else if (ch === '"' || ch === "'") {
      quote = ch
    } else if (ch in OPENERS) {
      depth++
    } else if (CLOSERS.has(ch) && --depth === 0) {
      return i
    }
  }
  return -1
}

export interface SignatureTextParam {
  name: string
  /** Declared type as written, without the default; '' when untyped. */
  annotation: string
  /** Default value as written, or null. */
  defaultValue: string | null
  /** Everything after the name, as written: ': int = 3', '=3' or ''. */
  tail: string
}

export interface SignatureText {
  /**
   * Text before the function name: 'def ' or '', with any lines above the
   * `def` line (an import, a comment).
   */
  prefix: string
  name: string
  params: SignatureTextParam[]
  /** Return annotation as written, or '' when there is none. */
  returns: string
  /** Text from the closing parenthesis to the final colon: ' -> int' or ''. */
  returnText: string
  /** Text from the final colon on: ':' or ''. */
  suffix: string
}

function parseParam(part: string): SignatureTextParam {
  const colon = part.indexOf(':')
  const equals = part.indexOf('=')
  const typed = colon !== -1 && (equals === -1 || colon < equals)
  const nameEnd = typed ? colon : equals === -1 ? part.length : equals
  const name = part.slice(0, nameEnd).trim()
  const tail = part.slice(name.length)
  const afterName = part.slice(typed ? colon + 1 : nameEnd)
  // "=" never appears inside an annotation, but may inside a default string
  const [annotation] = splitTopLevel(afterName, '=')
  const hasDefault = annotation.length < afterName.length
  return {
    name,
    annotation: typed ? annotation.trim() : '',
    defaultValue: hasDefault ? afterName.slice(annotation.length + 1).trim() : null,
    tail,
  }
}

/** Parameters of the list between a signature's parentheses. */
function parseParams(list: string): SignatureTextParam[] {
  return splitTopLevel(list)
    .map(part => part.trim())
    .filter(part => part !== '')
    .map(parseParam)
}

/**
 * Parameters of a signature, tolerating an unterminated list as the server
 * does; [] for text without parentheses.
 */
export function parameterTexts(signature: string): SignatureTextParam[] {
  const open = signature.indexOf('(')
  if (open === -1) {
    return []
  }
  const close = closingParen(signature, open)
  return parseParams(signature.slice(open + 1, close === -1 ? undefined : close))
}

/**
 * Read a signature, or null when it is not one: neither `def` nor a function
 * name before the parentheses, parentheses that do not close, or other text after them.
 */
export function parseSignatureText(signature: string | null | undefined): SignatureText | null {
  const text = (signature ?? '').trim()
  // After `def` any name is read, also a missing or an invalid one, so a form
  // that is being filled in reads back as it was left
  const head = /^((?:[^\n]*\n)*?[ \t]*(?:async\s+)?def\s+)([^\s(]*)\s*\(/.exec(text)
    ?? /^()([\p{L}_][\p{L}\p{N}_]*)\s*\(/u.exec(text)
  if (!head) {
    return null
  }
  const open = head[0].length - 1
  const close = closingParen(text, open)
  if (close === -1) {
    return null
  }
  const rest = text.slice(close + 1)
  const [returnText] = splitTopLevel(rest, ':')
  const annotation = returnText.trim()
  if (annotation && !annotation.startsWith('->')) {
    return null
  }
  return {
    prefix: head[1],
    name: head[2],
    params: parseParams(text.slice(open + 1, close)),
    returns: annotation.slice(2).trim(),
    returnText,
    suffix: rest.slice(returnText.length),
  }
}

/**
 * The signature text of the parts. Names, types and defaults come back as they
 * were written; the spacing between parameters does not (`f(a,b)`, a list over
 * several lines, a trailing comma). So this is for writing an edited signature:
 * an unedited one is saved as the stored text.
 */
export function buildSignatureText(signature: SignatureText): string {
  const params = signature.params.map(param => `${param.name}${param.tail}`).join(', ')
  return `${signature.prefix}${signature.name}(${params})${signature.returnText}${signature.suffix}`
}

/**
 * The declared type of a parameter as test values are checked against it: a
 * `None` default makes it optional (as on the server), and '' becomes 'Any'.
 */
export function declaredType(param: SignatureTextParam): string {
  if (!param.annotation) {
    return 'Any'
  }
  const optional = param.defaultValue === 'None' && !/^Optional\s*\[|\bNone\b/.test(param.annotation)
  return optional ? `Optional[${param.annotation}]` : param.annotation
}

// ===== EDITING =====

/** A signature with nothing filled in yet. */
export function emptySignatureText(): SignatureText {
  return { prefix: 'def ', name: '', params: [], returns: '', returnText: ' -> Any', suffix: ':' }
}

/** A new parameter: no name and no type chosen yet. */
export function emptyParam(): SignatureTextParam {
  return { name: '', annotation: '', defaultValue: null, tail: ': Any' }
}

/** The parameter with another type. Its default goes: it was of the old type. */
export function withType(param: SignatureTextParam, type: string): SignatureTextParam {
  return { name: param.name, annotation: type, defaultValue: null, tail: `: ${type || 'Any'}` }
}

/** The signature with another return type. */
export function withReturnType(signature: SignatureText, type: string): SignatureText {
  return { ...signature, returns: type, returnText: ` -> ${type || 'Any'}` }
}
