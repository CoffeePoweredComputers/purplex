/**
 * Display formatting for test-case calls when an earlier attempt is reloaded
 * from /api/submissions/history/. Mirrors the backend's call text used by the
 * live and last-submission paths: for Python, top-level string arguments use
 * json.dumps and every other value uses repr(); Java and C use the language's
 * own literals (see utils/valueFormat).
 *
 * Values arrive as JSON, so a Python float with an integral value (2.0) reaches
 * the browser as the number 2 and is shown as 2; that is the one case the
 * backend text (2.0) cannot be reproduced.
 */

import { formatCall, formatValue } from '../../utils/valueFormat'

/** Format one top-level argument the way the backend's call text does. */
export function formatTestValue(value: unknown, language?: string | null): string {
  return formatValue(value, language, 'call')
}

/**
 * Build the call text for a stored test result.
 *
 * TestExecution.input_values is the positional argument list, so an array is
 * rendered as the arguments themselves: [-3] -> clamp(-3), [1, 2] -> add(1, 2).
 */
export function reconstructFunctionCall(
  functionName: string,
  inputs: unknown,
  language?: string | null,
): string {
  return formatCall(functionName, inputs, language, 'call')
}
