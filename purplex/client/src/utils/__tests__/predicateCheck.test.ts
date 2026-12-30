import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { PREDICATE_BUILTINS, predicateProblem } from '../predicateCheck'

// Vitest runs in purplex/client
const handler = readFileSync('../problems_app/handlers/refute/handler.py', 'utf8')

describe('predicateProblem', () => {
  it('knows the functions the server lets a predicate use', () => {
    const [, table] = /PREDICATE_BUILTINS[^{]*\{([^}]*)\}/.exec(handler) ?? []
    const names = [...table.matchAll(/"(\w+)":/g)].map(match => match[1])
    expect([...PREDICATE_BUILTINS].sort()).toEqual(names.sort())
  })

  it.each([
    '',
    'result > 0',
    'result is not None and not (x in [1, 2])',
    'sum(result) == len(xs)',
    'result == sorted(xs, reverse=True)',
    'result.strip() == s.strip()',
    'all(item >= 0 for item in result)',
    'all(a < b for a, b in [(1, 2)])',
    '(lambda n, m: n > m)(result, x)',
    '(half := x / 2) < result',
    'result > 1e5 or result == 0x1f',
    'result == "unknown words (" + s',
    "result != 'it\\'s'",
    'result if x else 0',
    // Read by the server's parser, not here
    'result > 0 && x',
    'result >',
  ])('has nothing against %j', (predicate) => {
    expect(predicateProblem(predicate, ['x', 'xs', 's'])).toBeNull()
  })

  it.each([
    ['result > y', 'y'],
    ['results > 0', 'results'],
    ['print(result)', 'print'],
    ['y == result', 'y'],
    ['x.y > z.x', 'z'],
    ['valor_é > 0', 'valor_é'],
  ])('names what %j does not know', (predicate, name) => {
    expect(predicateProblem(predicate, ['x'])).toEqual({ key: 'unknownName', params: { name } })
  })

  it.each([
    ['import os', 'dangerous'],
    ['x.__class__ == int', 'dangerous'],
    ['(result > 0', 'parentheses'],
    ['result > 0)', 'parentheses'],
  ])('refuses %j: %s', (predicate, key) => {
    expect(predicateProblem(predicate, ['x'])?.key).toBe(key)
  })
})
