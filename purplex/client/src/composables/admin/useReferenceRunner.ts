/**
 * useReferenceRunner - every run of the author's code from the editor: the
 * tests against the reference solution, expected values from the reference
 * solution, the tests against the buggy code, a question to the reference
 * solution, a claim against a counterexample, and the calls students are shown.
 *
 * A result is stored with what produced it, so it is no longer shown once the
 * code, the signature, the language or the test changes.
 */

import { computed, type ComputedRef, type Ref, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import type {
  ClaimCheckResult,
  TestCaseDisplay,
  TestExecutionResult,
  TestResult,
} from '../../types';
import { normalizeSignatureType } from '../../utils/signatureForm';
import type { UseArgValuesReturn } from './useArgValues';
import type { UseProblemEditorReturn } from './useProblemEditor';
import type { UseTestCasesReturn } from './useTestCases';

export type RunKind = 'tests' | 'fill' | 'returns' | 'bug' | 'ask' | 'claim';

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

  /** Whether a test has fitting inputs and no expected value yet */
  canFillExpected: ComputedRef<boolean>;
  /** Ask the reference for the expected values that are empty */
  fillExpected: () => Promise<void>;
  /** The value the reference gave for the test at `index`, not confirmed yet */
  pendingFor: (index: number) => string | null;
  pendingCount: ComputedRef<number>;
  /** Put the pending values in the tests */
  confirmFill: () => void;
  discardFill: () => void;

  /** Whether a call has fitting inputs and no return value yet */
  canFillReturns: ComputedRef<boolean>;
  /** Put what the reference returns in the calls that show no return value */
  fillReturns: () => Promise<void>;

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
  const pending = ref<Record<string, { value: unknown }>>({});
  const asked = ref<{ key: string; value: unknown } | null>(null);
  const claimRun = ref<{ key: string; result: ClaimCheckResult } | null>(null);
  const bugRun = ref<{ key: string; failed: number; total: number } | null>(null);

  const rows = editor.testCases.testCases;
  const isBlank = (value: unknown): boolean => !String(value ?? '').trim();

  const setting = (): unknown[] => [
    editor.languageKey.value, editor.form.form.function_signature,
  ];
  // The values, not how they are typed: a save writes [1, 2] as [1,2]. An empty
  // field and None are the same value, so an empty one is told apart.
  const valuesOf = (table: UseTestCasesReturn): { inputs: unknown[]; expected: unknown }[] => {
    const told = (text: unknown, value: unknown): unknown => isBlank(text) ? [] : [value];
    return table.convertForBackend(
      editor.signature.functionParameters.value, editor.signature.returnType.value,
    ).map(({ inputs, expected_output }, index) => {
      const row = table.testCases.value[index];
      return {
        inputs: inputs.map((value, i) => told(row.inputs?.[i], value)),
        expected: told(row.expected_output, expected_output),
      };
    });
  };
  const testValues = computed(() => valuesOf(editor.testCases));
  const inputsKey = (inputs?: unknown[]): string => JSON.stringify([
    ...setting(), editor.form.form.reference_solution, inputs,
  ]);
  const testInputsKey = (index: number): string => inputsKey(testValues.value[index]?.inputs);
  const rowKey = (index: number): string => JSON.stringify([
    testInputsKey(index), testValues.value[index]?.expected,
  ]);
  const bugKey = (): string => JSON.stringify([
    ...setting(), editor.debugFixConfig.buggyCode.value,
    testValues.value,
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

  /** A row to ask the reference about: no output yet, and inputs of their types. */
  const isFillable = (table: UseTestCasesReturn, row: TestCaseDisplay): boolean => {
    const parameters = editor.signature.functionParameters.value;
    return isBlank(row.expected_output) && parameters.every(({ type }, i) =>
      !isBlank(row.inputs?.[i]) &&
      (table.isStoredInput(row, i, type) || !table.getParameterValidationError(row, i, parameters)));
  };
  const canFill = (table: UseTestCasesReturn): boolean =>
    table.testCases.value.some(row => isFillable(table, row));

  /** Run the rows that have their inputs and no output yet; each gets what the reference gave. */
  const runWithoutOutput = async (table: UseTestCasesReturn) => {
    const parameters = editor.signature.functionParameters.value;
    const returnType = editor.signature.returnType.value;
    const wanted = table.testCases.value
      .map((row, index) => ({ row, index }))
      .filter(({ row }) => isFillable(table, row));
    if (wanted.length === 0) {return [];}

    const values = valuesOf(table);
    const keys = wanted.map(({ index }) => inputsKey(values[index].inputs));
    const cases = table.convertForBackend(parameters, returnType);
    const { results: ran }: TestExecutionResult = await editor.runCode({
      testCases: wanted.map(({ index }) => ({
        ...cases[index], expected_output: emptyValueOf(returnType),
      })),
    });
    return ran.map((result, i) => ({ ...wanted[i], key: keys[i], result }));
  };

  /** Say which row gave no value, if any. */
  const reportFailed = (
    kind: RunKind, message: string, ran: { index: number; result: TestResult }[],
  ): void => {
    const failed = ran.find(({ result }) => result.error);
    if (failed) {
      errors.value = {
        ...errors.value,
        [kind]: t(message, { number: failed.index + 1, error: failed.result.error }),
      };
    }
  };

  const fillExpected = (): Promise<void> => run('fill', async () => {
    const ran = await runWithoutOutput(editor.testCases);
    if (ran.length === 0) {return;}
    pending.value = Object.fromEntries(ran
      .filter(({ result }) => !result.error)
      .map(({ key, result }) => [key, { value: result.actual_output }]));
    reportFailed('fill', 'admin.authoring.tests.fillFailed', ran);
  });

  const fillReturns = (): Promise<void> => run('returns', async () => {
    const { calls } = editor.promptConfig;
    const ran = await runWithoutOutput(calls);
    const values = valuesOf(calls);
    ran.forEach(({ row, key, result }) => {
      const now = values[calls.testCases.value.indexOf(row)];
      // Not over what the author wrote or changed meanwhile
      if (!result.error && now && isBlank(row.expected_output) && inputsKey(now.inputs) === key) {
        calls.setExpectedValue(row, result.actual_output, editor.signature.returnType.value);
      }
    });
    reportFailed('returns', 'admin.authoring.stimulus.fillFailed', ran);
  });

  const pendingValue = (index: number): { value: unknown } | null =>
    isBlank(rows.value[index]?.expected_output)
      ? pending.value[testInputsKey(index)] ?? null
      : null;

  const pendingFor = (index: number): string | null => {
    const found = pendingValue(index);
    return found && editor.testCases.formatForInput(found.value);
  };

  const pendingCount = computed(() =>
    rows.value.filter((_, index) => pendingFor(index) !== null).length
  );

  const confirmFill = (): void => {
    rows.value.forEach((row, index) => {
      const found = pendingValue(index);
      if (found) {
        editor.testCases.setExpectedValue(row, found.value, editor.signature.returnType.value);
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
    canFillExpected: computed(() => canFill(editor.testCases)),
    fillExpected,
    pendingFor,
    pendingCount,
    confirmFill,
    discardFill: () => {
      pending.value = {};
    },
    canFillReturns: computed(() => canFill(editor.promptConfig.calls)),
    fillReturns,
    checkBug,
    bugResult,
    ask,
    answer: computed(() => asked.value?.key === askKey() ? { value: asked.value.value } : null),
    checkClaim,
    claimResult: computed(() => claimRun.value?.key === claimKey() ? claimRun.value.result : null),
  };
};
