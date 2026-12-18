/**
 * Utility functions for properly formatting test values in the UI,
 * especially for handling falsy values that are legitimate outputs.
 */

import { formatValue } from './valueFormat';

/**
 * Check if a value is truly missing (null or undefined)
 * as opposed to being a legitimate falsy value like false, 0, "", [], {}
 */
export function isMissingValue(value: unknown): boolean {
  return value === null || value === undefined;
}

/**
 * Format a test value as a Python literal for display
 * Shows values exactly as they would appear in Python code
 */
export function formatTestValueAsPython(value: unknown): string {
  return formatValue(value, 'python', 'literal');
}

/**
 * Format a test value for display, preserving falsy values
 * and making them visually clear to students.
 * Values are written as literals of `language` (Python when absent).
 */
export function formatTestValue(value: unknown, language?: string | null): string {
  return formatValue(value, language, 'literal');
}

/**
 * Get a semantic label for the value type to help students understand
 * what their function returned
 */
export function getValueTypeLabel(value: unknown): string {
  if (isMissingValue(value)) {return 'none';}
  if (value === false || value === true) {return 'boolean';}
  if (value === '') {return 'empty-string';}
  if (Array.isArray(value) && value.length === 0) {return 'empty-array';}
  if (typeof value === 'object' && Object.keys(value).length === 0) {return 'empty-object';}
  if (typeof value === 'number' && value === 0) {return 'zero';}
  if (typeof value === 'number') {return 'number';}
  if (typeof value === 'string') {return 'string';}
  if (Array.isArray(value)) {return 'array';}
  if (typeof value === 'object') {return 'object';}
  return 'unknown';
}

/**
 * Get a CSS class for styling based on value type
 */
export function getValueDisplayClass(value: unknown): string {
  const type = getValueTypeLabel(value);
  return `test-value-${type}`;
}

/**
 * The error a test result carries in place of a value (a compile error, a
 * crash, a timeout), or null. Submission details send it as `error` and/or
 * `error_message`.
 */
export function testResultError(test: { error?: unknown; error_message?: unknown }): string | null {
  for (const candidate of [test.error, test.error_message]) {
    if (typeof candidate === 'string' && candidate.trim()) {
      return candidate;
    }
  }
  return null;
}
