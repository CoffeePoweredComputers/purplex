/**
 * One formatter for test values and calls shown to students and instructors.
 *
 * Values arrive as decoded JSON. Each is written as a literal of the
 * problem's programming language:
 *
 * - Python: always True, False and None. The screens use five slightly
 *   different renderings of strings and lists, each a named style (see
 *   PythonValueStyle).
 * - Java and C: the form the backend uses for the call text it sends
 *   (Language.format_value): true/false, null (Java) or NULL (C), strings
 *   double-quoted with JSON escapes, arrays as brace lists {1, 2}. So a call
 *   reads f({1, 2}, "a") in both languages; C's generated length arguments
 *   are not shown, as in the backend text.
 *
 * Values cannot carry the int/double distinction through JSON: a double with
 * an integral value (2.0) arrives as 2 and is shown as 2 in every language.
 */

/** The Python renderings the screens use. */
export type PythonValueStyle =
  /** Python literal, single-quoted strings without escaping (result panels) */
  | 'literal'
  /** Backend call text: json.dumps for top-level strings, repr otherwise */
  | 'call'
  /** Code feedback rows: as 'answer', but strings of their own unescaped */
  | 'compact'
  /** Answers to questions: JSON text, with None, True and False */
  | 'answer'
  /** Function call table: None, 'text', True/False, [a, b] */
  | 'table'

function hex(code: number, width: number): string {
  return code.toString(16).padStart(width, '0')
}

/** Python json.dumps(str) with the default ensure_ascii=True. */
export function jsonDumpsString(value: string): string {
  let out = '"'
  for (const ch of value) {
    for (let i = 0; i < ch.length; i++) {
      const code = ch.charCodeAt(i)
      const c = ch[i]
      if (c === '"') {out += '\\"'}
      else if (c === '\\') {out += '\\\\'}
      else if (c === '\n') {out += '\\n'}
      else if (c === '\r') {out += '\\r'}
      else if (c === '\t') {out += '\\t'}
      else if (c === '\b') {out += '\\b'}
      else if (c === '\f') {out += '\\f'}
      else if (code < 0x20 || code > 0x7e) {out += code === 0x7f ? c : `\\u${hex(code, 4)}`}
      else {out += c}
    }
  }
  return out + '"'
}

// ===== PYTHON =====

/** Python repr(str) for printable text: single quotes unless only ' appears. */
function reprString(value: string): string {
  const quote = value.includes("'") && !value.includes('"') ? '"' : "'"
  let out = quote
  for (const c of value) {
    const code = c.codePointAt(0) ?? 0
    if (c === quote || c === '\\') {out += '\\' + c}
    else if (c === '\n') {out += '\\n'}
    else if (c === '\r') {out += '\\r'}
    else if (c === '\t') {out += '\\t'}
    else if (code < 0x20 || code === 0x7f) {out += `\\x${hex(code, 2)}`}
    else {out += c}
  }
  return out + quote
}

/** Python repr() of a JSON-decoded value. */
function pythonRepr(value: unknown): string {
  if (value === null) {return 'None'}
  if (value === undefined) {return 'undefined'}
  if (typeof value === 'string') {return reprString(value)}
  if (typeof value === 'boolean') {return value ? 'True' : 'False'}
  if (typeof value === 'number') {return value.toString()}
  if (Array.isArray(value)) {
    return '[' + value.map(pythonRepr).join(', ') + ']'
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
    return '{' + entries.map(([k, v]) => `${reprString(k)}: ${pythonRepr(v)}`).join(', ') + '}'
  }
  return String(value)
}

/** Style 'call': one top-level argument the way the backend writes it. */
function pythonCallValue(value: unknown): string {
  return typeof value === 'string' ? jsonDumpsString(value) : pythonRepr(value)
}

/** Style 'literal': a Python literal as the result panels show it. */
function pythonLiteral(value: unknown): string {
  // Handle truly missing values
  if (value === null || value === undefined) {
    return 'None';
  }

  // Handle boolean values - Python uses True/False (capitalized)
  if (value === false) {return 'False';}
  if (value === true) {return 'True';}

  // Handle strings - Python typically uses single quotes
  if (typeof value === 'string') {
    // Empty string
    if (value === '') {return "''";}

    // Check if string contains single quotes
    if (value.includes("'") && !value.includes('"')) {
      // Use double quotes if string contains single quotes
      return `"${value}"`;
    } else if (value.includes("'")) {
      // Escape single quotes if string contains both types
      return `'${value.replace(/'/g, "\\'")}'`;
    } else {
      // Default to single quotes (Python convention)
      return `'${value}'`;
    }
  }

  // Handle numbers (including 0)
  if (typeof value === 'number') {
    return String(value);
  }

  // Handle arrays/lists
  if (Array.isArray(value)) {
    if (value.length === 0) {return '[]';}

    // Recursively format array elements as Python
    const elements = value.map(item => pythonLiteral(item));
    return `[${elements.join(', ')}]`;
  }

  // Handle objects/dicts
  if (typeof value === 'object' && value !== null) {
    const obj = value as Record<string, unknown>;
    const keys = Object.keys(obj);
    if (keys.length === 0) {return '{}';}

    // Format as Python dict with single-quoted keys
    const pairs = keys.map(key => {
      const formattedKey = pythonLiteral(key);
      const formattedValue = pythonLiteral(obj[key]);
      return `${formattedKey}: ${formattedValue}`;
    });
    return `{${pairs.join(', ')}}`;
  }

  // Default fallback
  return String(value);
}

/** Style 'answer': JSON text as a Python literal (None, True and False). */
function pythonAnswer(value: unknown): string {
  if (value === null) {return 'None'}
  if (typeof value === 'boolean') {return value ? 'True' : 'False'}
  if (Array.isArray(value)) {return `[${value.map(pythonAnswer).join(',')}]`}
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
    return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${pythonAnswer(v)}`).join(',')}}`
  }
  return JSON.stringify(value) ?? 'undefined'
}

/** Style 'compact': the code feedback rows' rendering. */
function pythonCompact(value: unknown): string {
  return typeof value === 'string' ? `"${value}"` : pythonAnswer(value)
}

/** Style 'table': the function call table's rendering. */
function pythonTable(value: unknown): string {
  if (value === null || value === undefined) {return 'None'}
  if (typeof value === 'string') {return `'${value}'`}
  if (typeof value === 'boolean') {return value ? 'True' : 'False'}
  if (Array.isArray(value)) {return `[${value.map(pythonTable).join(', ')}]`}
  return String(value)
}

const PYTHON_STYLES: Record<PythonValueStyle, (value: unknown) => string> = {
  literal: pythonLiteral,
  call: pythonCallValue,
  compact: pythonCompact,
  answer: pythonAnswer,
  table: pythonTable,
}

// ===== JAVA AND C =====

/** Invisible characters: controls, and separators other than the space. */
const NOT_PRINTABLE = /[\p{C}\p{Z}]/u

/**
 * A string as Java or C writes it: JSON's escapes, with letters of every
 * script as they are ("é") and invisible characters as \uXXXX. Mirrors
 * display_string in languages/literals.py.
 */
function cFamilyString(value: string): string {
  let out = ''
  for (const ch of value) {
    if (ch === ' ' || (ch !== '"' && ch !== '\\' && !NOT_PRINTABLE.test(ch))) {
      out += ch
    } else {
      out += ch === '\x7f' ? '\\u007f' : jsonDumpsString(ch).slice(1, -1)
    }
  }
  return `"${out}"`
}

interface CFamilySpelling {
  nullLiteral: string
  nan: string
  positiveInfinity: string
  negativeInfinity: string
}

const JAVA_SPELLING: CFamilySpelling = {
  nullLiteral: 'null',
  nan: 'Double.NaN',
  positiveInfinity: 'Double.POSITIVE_INFINITY',
  negativeInfinity: 'Double.NEGATIVE_INFINITY',
}

const C_SPELLING: CFamilySpelling = {
  nullLiteral: 'NULL',
  nan: 'NAN',
  positiveInfinity: 'INFINITY',
  negativeInfinity: '-INFINITY',
}

function cFamilyValue(value: unknown, spelling: CFamilySpelling): string {
  if (value === null || value === undefined) {return spelling.nullLiteral}
  if (typeof value === 'boolean') {return value ? 'true' : 'false'}
  if (typeof value === 'number') {
    if (Number.isNaN(value)) {return spelling.nan}
    if (value === Infinity) {return spelling.positiveInfinity}
    if (value === -Infinity) {return spelling.negativeInfinity}
    return String(value)
  }
  if (typeof value === 'string') {return cFamilyString(value)}
  if (Array.isArray(value)) {
    return '{' + value.map(item => cFamilyValue(item, spelling)).join(', ') + '}'
  }
  // Maps and other shapes are Python-only; show them as JSON.
  if (typeof value === 'object') {return JSON.stringify(value)}
  return String(value)
}

// ===== PUBLIC API =====

/** Whether values of `language` use the Python renderings (missing = Python). */
export function isPythonLanguage(language?: string | null): boolean {
  return typeof language !== 'string' || language === '' || language === 'python'
}

/**
 * Write one test value (argument, expected or actual output) as a literal
 * of `language`. `pythonStyle` picks the Python rendering a screen used
 * before languages existed; it does not affect Java or C.
 */
export function formatValue(
  value: unknown,
  language?: string | null,
  pythonStyle: PythonValueStyle = 'literal',
): string {
  if (isPythonLanguage(language)) {
    return PYTHON_STYLES[pythonStyle](value)
  }
  return cFamilyValue(value, language === 'c' ? C_SPELLING : JAVA_SPELLING)
}

/**
 * Write a call `name(arg, ...)` for display. `args` is the positional
 * argument list; a string is taken as already-formatted argument text, and
 * a missing list shows `name(...)`.
 */
export function formatCall(
  functionName: string,
  args: unknown,
  language?: string | null,
  pythonStyle: PythonValueStyle = 'call',
): string {
  if (args === undefined || args === null) {
    return `${functionName}(...)`
  }
  if (typeof args === 'string') {
    return `${functionName}(${args})`
  }
  const format = (value: unknown): string => formatValue(value, language, pythonStyle)
  if (Array.isArray(args)) {
    return `${functionName}(${args.map(format).join(', ')})`
  }
  return `${functionName}(${format(args)})`
}
