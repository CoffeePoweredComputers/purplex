/**
 * cFamilyLiteral - Parse a Java or C literal typed in the probe call line.
 *
 * The sibling of pythonLiteral for the other languages: it reads the form
 * valueFormat displays (true, "text", {1, 2, 3}) and gives the same nodes, so
 * probeArgs can check types and convert to the JSON value the API takes.
 * Pure functions.
 */
import type { LiteralNode } from './pythonLiteral'

/** Single-character escapes of Java (JLS 3.10.7) and C (C11 6.4.4.4). */
const JAVA_ESCAPES: Record<string, string> = {
  b: '\b', t: '\t', n: '\n', f: '\f', r: '\r', s: ' ', '"': '"', "'": "'", '\\': '\\',
}
const C_ESCAPES: Record<string, string> = {
  a: '\x07', b: '\b', f: '\f', n: '\n', r: '\r', t: '\t', v: '\v', '"': '"', "'": "'", '?': '?', '\\': '\\',
}

const JAVA_OCTAL = /[0-3][0-7]{0,2}|[4-7][0-7]?/y
const JAVA_UNICODE = /u+([0-9a-fA-F]{4})/y
const C_OCTAL = /[0-7]{1,3}/y
const C_HEX = /x([0-9a-fA-F]+)/y
// \uXXXX also accepts surrogate halves, which C does not: characters above
// U+FFFF are displayed as a surrogate pair, and a displayed value can be retyped
const C_UNICODE = /u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})/y

const NUMBER_TOKEN = /[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?/y
const NAME_TOKEN = /[A-Za-z_]\w*/y
const LONE_SURROGATE = /\p{Surrogate}/u

function matchAt(pattern: RegExp, text: string, pos: number): RegExpExecArray | null {
  pattern.lastIndex = pos
  return pattern.exec(text)
}

interface Escape {
  char: string
  /** Characters used after the backslash */
  length: number
}

function parseJavaEscape(text: string, pos: number): Escape | null {
  const octal = matchAt(JAVA_OCTAL, text, pos)
  if (octal) {
    return { char: String.fromCharCode(parseInt(octal[0], 8)), length: octal[0].length }
  }
  const unicode = matchAt(JAVA_UNICODE, text, pos)
  if (unicode) {
    return { char: String.fromCharCode(parseInt(unicode[1], 16)), length: unicode[0].length }
  }
  const char = JAVA_ESCAPES[text[pos]]
  return char === undefined ? null : { char, length: 1 }
}

function parseCEscape(text: string, pos: number): Escape | null {
  const octal = matchAt(C_OCTAL, text, pos)
  const hex = matchAt(C_HEX, text, pos)
  const byte = octal ?? hex
  if (byte) {
    // An octal or hex escape is one byte; above 0x7F it is not a character
    const code = octal ? parseInt(octal[0], 8) : parseInt((hex as RegExpExecArray)[1], 16)
    return code > 0x7f ? null : { char: String.fromCharCode(code), length: byte[0].length }
  }
  const unicode = matchAt(C_UNICODE, text, pos)
  if (unicode) {
    const code = parseInt(unicode[1] ?? unicode[2], 16)
    return code > 0x10ffff ? null : { char: String.fromCodePoint(code), length: unicode[0].length }
  }
  const char = C_ESCAPES[text[pos]]
  return char === undefined ? null : { char, length: 1 }
}

/**
 * Parse a Java or C literal: decimal numbers, true/false, double-quoted
 * strings and brace arrays ({1, 2}; [1, 2] is accepted too), trailing comma
 * allowed. Returns null when the text is not such a literal, when an int has a
 * leading zero (octal in both languages), or when a string cannot be passed
 * on: half a surrogate pair, or a NUL in C.
 */
export function parseCFamilyLiteral(text: string, language: string): LiteralNode | null {
  const isC = language === 'c'
  const parseEscape = isC ? parseCEscape : parseJavaEscape
  let pos = 0

  const skipSpace = () => {
    while (pos < text.length && /\s/.test(text[pos])) {
      pos++
    }
  }

  const parseString = (): LiteralNode | null => {
    pos++
    let out = ''
    while (pos < text.length) {
      const ch = text[pos++]
      if (ch === '"') {
        return LONE_SURROGATE.test(out) || (isC && out.includes('\0')) ? null : { k: 'str', v: out }
      }
      if (ch !== '\\') {
        out += ch
        continue
      }
      const escape = parseEscape(text, pos)
      if (!escape) {
        return null
      }
      out += escape.char
      pos += escape.length
    }
    return null
  }

  const parseArray = (close: string): LiteralNode | null => {
    pos++
    const items: LiteralNode[] = []
    for (;;) {
      skipSpace()
      if (text[pos] === close) {
        pos++
        return { k: 'list', items }
      }
      const item = parseValue()
      if (!item) {
        return null
      }
      items.push(item)
      skipSpace()
      if (text[pos] === ',') {
        pos++
      } else if (text[pos] !== close) {
        return null
      }
    }
  }

  const parseValue = (): LiteralNode | null => {
    skipSpace()
    switch (text[pos]) {
      case '"':
        return parseString()
      case '{':
        return parseArray('}')
      case '[':
        return parseArray(']')
    }
    const num = matchAt(NUMBER_TOKEN, text, pos)
    if (num) {
      pos += num[0].length
      const v = Number(num[0])
      if (!Number.isFinite(v)) {
        return null
      }
      if (num[1].includes('.') || num[2]) {
        return { k: 'float', v }
      }
      return /^0\d/.test(num[1]) ? null : { k: 'int', v }
    }
    const name = matchAt(NAME_TOKEN, text, pos)?.[0]
    if (name === 'true' || name === 'false') {
      pos += name.length
      return { k: 'bool', v: name === 'true' }
    }
    return null
  }

  const node = parseValue()
  skipSpace()
  return node && pos === text.length ? node : null
}
