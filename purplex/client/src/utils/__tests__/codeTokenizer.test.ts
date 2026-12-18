import { describe, expect, it } from 'vitest'
import { plainLines, tokenizeCode } from '../codeTokenizer'
import { ensureAceMode, isAceModeReady } from '../aceModes'

const JAVA = 'static int f(int x) {\n    return x; // done\n}'

describe('tokenizeCode', () => {
  it('gives plain lines for a mode that is not loaded or not bundled', () => {
    expect(isAceModeReady('cobol')).toBe(false)
    expect(tokenizeCode('a\nb', 'cobol')).toEqual(plainLines('a\nb'))
    expect(tokenizeCode('a\nb', 'text')).toEqual([[{ type: 'text', value: 'a' }], [{ type: 'text', value: 'b' }]])
  })

  it('tokenizes Java with the bundled Ace mode once it is loaded, one entry per line', async () => {
    expect(await ensureAceMode('java')).toBe(true)
    const lines = tokenizeCode(JAVA, 'java')

    expect(lines).toHaveLength(3)
    expect(lines.map(tokens => tokens.map(t => t.value).join(''))).toEqual(JAVA.split('\n'))
    expect(lines[0].some(t => t.type.includes('keyword') && t.value === 'int')).toBe(true)
    expect(lines[1].some(t => t.type.includes('comment'))).toBe(true)
  })

  it('tokenizes C with the c_cpp mode', async () => {
    expect(await ensureAceMode('c_cpp')).toBe(true)
    const lines = tokenizeCode('int f(int x) {\n  return x;\n}', 'c_cpp')
    expect(lines).toHaveLength(3)
    expect(lines[1].map(t => t.value).join('')).toBe('  return x;')
  })

  it('does not bundle unknown modes', async () => {
    expect(await ensureAceMode('cobol')).toBe(false)
  })
})
