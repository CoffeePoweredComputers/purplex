/**
 * useReferenceRunner - every run of the author's code from the editor: the
 * tests against the reference solution, expected values from the reference
 * solution, the tests against the buggy code, a question to the reference
 * solution, and a claim against a counterexample.
 *
 * A result is stored with what produced it, so it is no longer shown once the
 * code, the signature, the language or the test changes.
 */

import { computed, type ComputedRef, type Ref, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import type { ClaimCheckResult, TestExecutionResult, TestResult } from '../../types';
import { normalizeSignatureType } from '../../utils/signatureForm';
import type { UseArgValuesReturn } from './useArgValues';
import type { UseProblemEditorReturn } from './useProblemEditor';

export type RunKind = 'tests' | 'fill' | 'bug' | 'ask' | 'claim';

export interface BugCheckResult {
  failed: number;
  total: number;
  /** Whether the code or the tests changed since the check */
  outdated: boolean;
}

export interface UseReferenceRunnerReturn {
  /** The run in progress, if any */
  running: Ref<RunKind | null>;
  /** Why the last run gave no results, by run */
  errors: Ref<Partial<Record<RunKind, string>>>;

  runTests: () => Promise<void>;
  /** The result of the test at `index`, or null when it was not run as it is now */
  resultFor: (index: number) => TestResult | null;
  /** Counts of the tests as they are now */
  summary: ComputedRef<{ passed: number; failed: number; notRun: number }>;

  /** Ask the reference for the expected values that are empty */
  fillExpected: () => Promise<void>;
  /** The value the reference gave for the test at `index`, not confirmed yet */
  pendingFor: (index: number) => string | null;
  pendingCount: ComputedRef<number>;
  /** Put the pending values in the tests */
  confirmFill: () => void;
  discardFill: () => void;

  checkBug: () => Promise<void>;
  bugResult: ComputedRef<BugCheckResult | null>;

  /** Ask the reference solution the author's question */
  ask: () => Promise<void>;
  /** The answer, or null when this question was not asked of this code */
  answer: ComputedRef<{ value: unknown } | null>;
  /** Check the claim against the counterexample the author knows */
  checkClaim: () => Promise<void>;
  /** The outcome, or null when it is not about the claim and code as they are now */
  claimResult: ComputedRef<ClaimCheckResult | null>;
}

/** A value of the type, for a request that must have an expected output. */
const EMPTY_VALUES: Record<string, unknown> = { int: 0, float: 0, bool: false, str: '' };

function emptyValueOf(type: string): unknown {
  const canonical = normalizeSignatureType(type);
  return canonical.startsWith('list[') ? [] : EMPTY_VALUES[canonical] ?? null;
}

export const useReferenceRunner = (
  editor: UseProblemEditorReturn, question: UseArgValuesReturn,
): UseReferenceRunnerReturn => {
  const { t } = useI18n();
  const running = ref<RunKind | null>(null);
  const errors = ref<Partial<Record<RunKind, string>>>({});
  const results = ref<Record<string, TestResult>>({});
  const pending = ref<Record<string, string>>({});
  const asked = ref<{ key: string; value: unknown } | null>(null);
  const claimRun = ref<{ key: string; result: ClaimCheckResult } | null>(null);
  const bugRun = ref<{ key: string; failed: number; total: number } | null>(null);

  const rows = editor.testCases.testCases;
  const isBlank = (value: unknown): boolean => !String(value ?? '').trim();

  const setting = (): unknown[] => [
    editor.languageKey.value, editor.form.form.function_signature,
  ];
  const inputsKey = (index: number): string => JSON.stringify([
    ...setting(), editor.form.form.reference_solution, rows.value[index]?.inputs,
  ]);
  const rowKey = (index: number): string => JSON.stringify([
    inputsKey(index), rows.value[index]?.expected_output,
  ]);
  const bugKey = (): string => JSON.stringify([
    ...setting(), editor.debugFixConfig.buggyCode.value,
    rows.value.map(row => [row.inputs, row.expected_output]),
  ]);

  const callKey = (call: UseArgValuesReturn, ...rest: unknown[]): string => JSON.stringify([
    ...setting(), editor.form.form.reference_solution, call.cells.value, ...rest,
  ]);
  const askKey = (): string => callKey(question);
  const claimKey = (): string =>
    callKey(editor.refuteConfig.counterexample, editor.refuteConfig.claimPredicate.value);

  /** Run one at a time; a second click while one runs does nothing. */
  const run = async (kind: RunKind, action: () => Promise<void>): Promise<void> => {
    if (running.value) {return;}
    running.value = kind;
    errors.value = { ...errors.value, [kind]: undefined };
    try {
      await action();
    } catch (error) {
      const { error: text, message } = (error ?? {}) as { error?: string; message?: string };
      errors.value = {
        ...errors.value, [kind]: text || message || t('admin.authoring.run.failed'),
      };
    } finally {
      running.value = null;
    }
  };

  const runTests = (): Promise<void> => run('tests', async () => {
    const keys = rows.value.map((_, index) => rowKey(index));
    const { results: ran } = await editor.runCode();
    results.value = Object.fromEntries(ran.map((result, index) => [keys[index], result]));
  });

  const resultFor = (index: number): TestResult | null => results.value[rowKey(index)] ?? null;

  const summary = computed(() => {
    const all = rows.value.map((_, index) => resultFor(index));
    const passed = all.filter(result => result?.isSuccessful).length;
    const notRun = all.filter(result => !result).length;
    return { passed, notRun, failed: all.length - passed - notRun };
  });

  const fillExpected = (): Promise<void> => run('fill', async () => {
    const parameters = editor.signature.functionParameters.value;
    const returnType = editor.signature.returnType.value;
    const wanted = rows.value
      .map((row, index) => ({ row, index }))
      .filter(({ row }) =>
        isBlank(row.expected_output) && parameters.every((_, i) => !isBlank(row.inputs?.[i])))
      .map(({ index }) => index);
    if (wanted.length === 0) {return;}

    const keys = wanted.map(inputsKey);
    const cases = editor.testCases.convertForBackend(parameters, returnType);
    const { results: ran }: TestExecutionResult = await editor.runCode({
      testCases: wanted.map(index => ({
        ...cases[index], expected_output: emptyValueOf(returnType),
      })),
    });
    const values: Record<string, string> = {};
    ran.forEach((result, i) => {
      if (!result.error) {
        values[keys[i]] = editor.testCases.formatForInput(result.actual_output);
      }
    });
    pending.value = values;
    const failed = ran.findIndex(result => result.error);
    if (failed !== -1) {
      errors.value = {
        ...errors.value,
        fill: t('admin.authoring.tests.fillFailed', {
          number: wanted[failed] + 1, error: ran[failed].error,
        }),
      };
    }
  });

  const pendingFor = (index: number): string | null =>
    isBlank(rows.value[index]?.expected_output) ? pending.value[inputsKey(index)] ?? null : null;

  const pendingCount = computed(() =>
    rows.value.filter((_, index) => pendingFor(index) !== null).length
  );

  const confirmFill = (): void => {
    rows.value.forEach((row, index) => {
      const value = pendingFor(index);
      if (value !== null) {
        editor.testCases.updateExpected(row, value);
      }
    });
    pending.value = {};
  };

  const checkBug = (): Promise<void> => run('bug', async () => {
    const key = bugKey();
    bugRun.value = null;
    const { results: ran } = await editor.runCode({ code: editor.debugFixConfig.buggyCode.value });
    bugRun.value = {
      key, total: ran.length, failed: ran.filter(result => !result.isSuccessful).length,
    };
  });

  const bugResult = computed(() => bugRun.value && {
    failed: bugRun.value.failed,
    total: bugRun.value.total,
    outdated: bugRun.value.key !== bugKey(),
  });

  const ask = async (): Promise<void> => {
    const inputs = question.inOrder.value;
    if (!inputs) {return;}
    await run('ask', async () => {
      const key = askKey();
      asked.value = null;
      const { results: [result] } = await editor.runCode({
        testCases: [{ inputs, expected_output: emptyValueOf(editor.signature.returnType.value) }],
      });
      if (!result || result.error) {
        throw new Error(result?.error || t('admin.authoring.run.failed'));
      }
      asked.value = { key, value: result.actual_output };
    });
  };

  const checkClaim = async (): Promise<void> => {
    const inputs = editor.refuteConfig.counterexample.value.value;
    if (!inputs) {return;}
    await run('claim', async () => {
      const key = claimKey();
      claimRun.value = null;
      claimRun.value = { key, result: await editor.checkClaim(inputs) };
    });
  };

  // Why a call failed is about that call and that code
  const forget = (kind: RunKind) => (): void => {
    errors.value = { ...errors.value, [kind]: undefined };
  };
  watch(askKey, forget('ask'));
  watch(claimKey, forget('claim'));

  return {
    running,
    errors,
    runTests,
    resultFor,
    summary,
    fillExpected,
    pendingFor,
    pendingCount,
    confirmFill,
    discardFill: () => {
      pending.value = {};
    },
    checkBug,
    bugResult,
    ask,
    answer: computed(() => asked.value?.key === askKey() ? { value: asked.value.value } : null),
    checkClaim,
    claimResult: computed(() => claimRun.value?.key === claimKey() ? claimRun.value.result : null),
  };
};
