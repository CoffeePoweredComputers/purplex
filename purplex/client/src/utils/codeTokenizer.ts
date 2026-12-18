import ace from 'ace-builds'
import { type TokenizedLine, tokenizePython } from './pythonTokenizer'
import { isAceModeReady } from './aceModes'

export type { SyntaxToken, TokenizedLine } from './pythonTokenizer'

interface AceTokenizer {
  getLineTokens(line: string, state: unknown): { tokens: TokenizedLine; state: unknown }
}

interface AceModeModule {
  Mode?: new () => { getTokenizer(): AceTokenizer }
}

/** Each line as a single untyped token: plain text, no highlighting. */
export function plainLines(code: string): TokenizedLine[] {
  return code.split('\n').map(line => [{ type: 'text', value: line }])
}

/**
 * Tokenize source code with the tokenizer of an Ace mode, threading state
 * line by line. Python keeps its own tokenizer. A mode that is not loaded
 * (see utils/aceModes) gives plain lines, so the caller still shows the
 * code and its line-level highlighting.
 */
export function tokenizeCode(code: string, aceMode: string): TokenizedLine[] {
  if (aceMode === 'python') {
    return tokenizePython(code)
  }
  if (!isAceModeReady(aceMode) || aceMode === 'text') {
    return plainLines(code)
  }
  const modeModule = ace.require(`ace/mode/${aceMode}`) as AceModeModule | undefined
  if (!modeModule?.Mode) {
    return plainLines(code)
  }
  const tokenizer = new modeModule.Mode().getTokenizer()
  const result: TokenizedLine[] = []
  let state: unknown = 'start'
  for (const line of code.split('\n')) {
    const lineResult = tokenizer.getLineTokens(line, state)
    result.push(lineResult.tokens)
    state = lineResult.state
  }
  return result
}
