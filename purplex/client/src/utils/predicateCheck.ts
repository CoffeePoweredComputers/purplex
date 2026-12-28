/**
 * Problems of a claim predicate that can be told while it is typed: a Python
 * expression over the function's result and arguments, whatever the problem's
 * language. The server reads it with Python's own parser on save and check.
 */

/** PREDICATE_BUILTINS in problems_app/handlers/refute/handler.py; a test compares them. */
export const PREDICATE_BUILTINS = [
  'abs', 'all', 'any', 'bool', 'len', 'max', 'min', 'sorted', 'sum', 'isinstance',
  'int', 'float', 'str', 'list', 'dict', 'set', 'tuple', 'True', 'False', 'None',
] as const

const KEYWORDS = ['and', 'or', 'not', 'in', 'is', 'if', 'else', 'for', 'lambda']

export interface PredicateProblem {
  /** Under admin.authoring.claim.predicateProblems */
  key: 'dangerous' | 'parentheses' | 'unknownName'
  params?: Record<string, string>
}

const STRING = /[a-z]{0,2}("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')/gi
/** A name that is not an attribute, part of a number or a keyword argument */
const NAME = /(?<![\p{L}\p{N}_.])[\p{L}_][\p{L}\p{N}_]*(?!\s*=(?!=)|[\p{L}\p{N}_])/gu
const NAMES_IN = /[\p{L}_][\p{L}\p{N}_]*/gu

/** Names the expression itself gives a value: comprehensions, lambdas and :=. */
function boundNames(code: string): string[] {
  const targets = [
    ...[...code.matchAll(/\bfor\b([\s\S]*?)\bin\b/g)].map(match => match[1]),
    ...[...code.matchAll(/\blambda\b([^:]*):/g)].map(match => match[1]),
    ...[...code.matchAll(/([\p{L}_][\p{L}\p{N}_]*)\s*:=/gu)].map(match => match[1]),
  ]
  return targets.flatMap(target => target.match(NAMES_IN) ?? [])
}

/** The first problem of a predicate over `parameters`, or null. */
export function predicateProblem(
  predicate: string, parameters: readonly string[],
): PredicateProblem | null {
  const code = predicate.replace(STRING, '0')
  if (/\bimport\b|__/.test(code)) {
    return { key: 'dangerous' }
  }
  if (code.split('(').length !== code.split(')').length) {
    return { key: 'parentheses' }
  }
  const known = new Set<string>([
    'result', ...parameters, ...PREDICATE_BUILTINS, ...KEYWORDS, ...boundNames(code),
  ])
  const unknown = (code.match(NAME) ?? []).find(name => !known.has(name))
  return unknown ? { key: 'unknownName', params: { name: unknown } } : null
}
