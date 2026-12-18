/**
 * Shared shapes and formatting for the per-test rows shown in code feedback.
 */

import { formatValue } from '../../../utils/valueFormat'

/** One graded test as the feedback components receive it (backend row, flattened). */
export interface FeedbackTestRow {
  function_call: string
  expected_output: unknown
  actual_output: unknown
  isSuccessful: boolean
  error?: string
  /** Legacy field */
  pass?: boolean
}

export function isPassingRow(test: FeedbackTestRow): boolean {
  return Boolean(test.isSuccessful || test.pass)
}

/**
 * Render a test value as a literal of `language` (Python when absent).
 */
export function formatTestValue(value: unknown, language?: string | null): string {
  return formatValue(value, language, 'compact')
}
