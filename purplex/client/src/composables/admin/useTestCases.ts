/**
 * useTestCases - Manages test case state and operations for the admin editor.
 *
 * This composable handles all test case-related operations including:
 * - CRUD operations for test cases
 * - Parameter and output value management
 * - Type detection and validation
 * - Conversion between frontend and backend formats
 */

import { computed, type ComputedRef, type Ref, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import type { StoredTestValue, TestCaseDisplay, TestExecutionResult } from '@/types';
import {
  autoDetectTypeFromInput,
  convertWithDeclaredType,
  formatValueForInput,
  getPlaceholderForType,
  parseTypeAnnotation,
  validateValueAgainstType,
} from '@/utils/typeSystem';
import {
  groupTestCaseMessages,
  languageValueIssue,
  signatureTypeLabel,
  valuePlaceholder,
} from '../../utils/signatureForm';
import {
  DEFAULT_PROGRAMMING_LANGUAGE,
  getLanguageInfo,
  resolveLanguageKey,
} from '../useProgrammingLanguages';
import type { FunctionParameter, TypeSpec } from './useFunctionSignature';
import { parseCFamilyLiteral } from '../../components/activities/inputs/shared/cFamilyLiteral';
import { toValue } from '../../components/activities/inputs/shared/pythonLiteral';
import { normalizePrimitiveType } from '../../components/activities/inputs/shared/probeArgs';

// ===== TYPES =====

/** The signature's parameters, as useFunctionSignature gives them out. */
type Parameters = readonly Readonly<Pick<FunctionParameter, 'type'>>[];

export interface UseTestCasesReturn {
  /** Test cases array - SINGLE SOURCE OF TRUTH */
  testCases: Ref<TestCaseDisplay[]>;
  /** Whether tests can be run */
  canTest: ComputedRef<boolean>;
  /** Reason why tests cannot be run (null if can test) */
  canTestReason: ComputedRef<string | null>;

  // CRUD operations
  /** Add a new test case with specified number of input fields */
  addTestCase: (inputCount?: number) => void;
  /** Remove a test case by index */
  removeTestCase: (index: number) => void;
  /** Add an empty input to every test case, for a parameter added at `index` */
  insertInput: (index: number) => void;
  /** Remove the input at `index` from every test case, with its parameter */
  removeInput: (index: number) => void;
  /** Whether an input is still the stored one: not edited, and read as `declaredType` */
  isStoredInput: (testCase: TestCaseDisplay, paramIndex: number, declaredType: string) => boolean;
  /** Whether the expected output is still the stored one */
  isStoredOutput: (testCase: TestCaseDisplay, returnType: string) => boolean;
  /** A value from the server as the editor writes it in a field */
  formatForInput: (value: unknown) => string;
  /** Set all test cases (direct assignment) */
  setTestCases: (cases: TestCaseDisplay[]) => void;
  /**
   * Load test cases from backend format (converts and sets), with the declared
   * types they are stored under
   */
  loadFromBackend: (
    cases: TestCaseDisplay[],
    functionParameters?: Parameters,
    returnType?: string,
  ) => void;

  // Parameter methods
  /** Get parameter value for display */
  getParameterDisplayValue: (testCase: TestCaseDisplay, paramIndex: number) => string;
  /** Update parameter value */
  updateParameterValue: (testCase: TestCaseDisplay, paramIndex: number, value: string) => void;
  /** Get validation error for a parameter */
  getParameterValidationError: (
    testCase: TestCaseDisplay,
    paramIndex: number,
    functionParameters: Parameters
  ) => string | null;
  /** Get detected type for a parameter */
  getParameterDetectedType: (testCase: TestCaseDisplay, paramIndex: number) => string;
  /** Get CSS class for parameter type badge */
  getParameterTypeClass: (
    testCase: TestCaseDisplay,
    paramIndex: number,
    functionParameters: Parameters
  ) => string;
  /** Get type info tooltip for parameter */
  getParameterTypeInfo: (
    testCase: TestCaseDisplay,
    paramIndex: number,
    functionParameters: Parameters
  ) => string;
  /** Get placeholder for parameter input */
  getParameterPlaceholder: (type: string) => string;

  // Output methods
  /** Get expected output display value */
  getExpectedDisplay: (testCase: TestCaseDisplay) => string;
  /** Update expected output */
  updateExpected: (testCase: TestCaseDisplay, value: string) => void;
  /** Get validation error for output */
  getOutputValidationError: (testCase: TestCaseDisplay, returnType: string) => string | null;
  /** Get detected type for output */
  getOutputDetectedType: (testCase: TestCaseDisplay) => string;
  /** Get CSS class for output type badge */
  getOutputTypeClass: (testCase: TestCaseDisplay, returnType: string) => string;
  /** Get type info tooltip for output */
  getOutputTypeInfo: (testCase: TestCaseDisplay, returnType: string) => string;
  /** Get placeholder for output input */
  getOutputPlaceholder: (returnType: string) => string;

  // Test result methods
  /** Check if test at index passed */
  isTestPassed: (index: number, testResults: TestExecutionResult | null) => boolean;
  /** Check if test at index failed */
  isTestFailed: (index: number, testResults: TestExecutionResult | null) => boolean;
  /** Get CSS class for test status */
  getStatusClass: (index: number, testResults: TestExecutionResult | null) => string;
  /** Get status text for test */
  getStatusText: (index: number, testResults: TestExecutionResult | null) => string;

  // Conversion methods
  /** Convert test cases for backend API */
  convertForBackend: (
    functionParameters?: Parameters,
    returnType?: string,
  ) => Array<{
    inputs: unknown[];
    expected_output: unknown;
    description: string;
    is_hidden: boolean;
    is_sample: boolean;
    order: number;
    /** The stored test case this one is; a new one has none */
    id?: number;
    /** Positions of the inputs the author did not edit: the stored ones stay */
    kept_inputs?: number[];
    /** Whether the stored expected output stays */
    kept_expected_output?: boolean;
  }>;
  /** Convert backend test cases for editing */
  convertFromBackend: (
    backendCases: TestCaseDisplay[],
    functionParameters?: Parameters,
    returnType?: string,
  ) => TestCaseDisplay[];

  // Utility
  /** Get CSS class for type badge */
  getTypeClass: (detectedType: string, hasError?: boolean) => string;
  /** A declared type as the problem's language writes it */
  getTypeLabel: (type: string) => string;
  /**
   * Whether value fields show the detected (Python) type badge. Only for the
   * default language: other languages show their declared type names only.
   */
  showsDetectedType: () => boolean;

  // Server validation errors
  /** Messages from the last failed save, per test case index */
  serverErrors: Ref<Record<number, string[]>>;
  /**
   * Record the server's test case messages from a failed save, next to the
   * test case each names. Returns the messages that name no test case.
   */
  setServerErrors: (messages: readonly string[]) => string[];
  /** Forget all server messages */
  clearServerErrors: () => void;
  /** Server messages for the test case at `index` */
  getServerErrors: (index: number) => string[];
}

export interface UseTestCasesOptions {
  /**
   * Programming language of the problem (null = the default language). For
   * a language other than Python, values are also checked against that
   * language's limits, and placeholders and type labels use its types.
   */
  language?: Ref<string | null>;
}

// ===== COMPOSABLE =====

export const useTestCases = (options: UseTestCasesOptions = {}): UseTestCasesReturn => {
  const { t } = useI18n();
  const testCases = ref<TestCaseDisplay[]>([]);
  const serverErrors = ref<Record<number, string[]>>({});

  /** The problem's language when it is not the default one, else null. */
  const typedLanguage = (): string | null => {
    const key = resolveLanguageKey(options.language?.value);
    return key === DEFAULT_PROGRAMMING_LANGUAGE ? null : key;
  };

  /**
   * Message for a value in a typed language: its own limits first (no null,
   * 32-bit ints, one-dimensional arrays), then a type mismatch in its terms.
   */
  const typedValueError = (
    value: unknown,
    declaredType: string,
    language: string,
    fitsType: boolean,
  ): string | null => {
    const label = getLanguageInfo(language)?.label ?? language;
    const issue = languageValueIssue(value, declaredType, language, label);
    if (issue) {
      return t(`admin.editors.testCasesValidation.${issue.key}`, issue.params ?? {});
    }
    if (!fitsType) {
      return t('admin.editors.testCasesValidation.typeMismatch', {
        language: label,
        type: signatureTypeLabel(declaredType, language),
      });
    }
    return null;
  };

  /**
   * Validation message for a converted value against its declared type. For
   * the default language, typeSystem's message, unchanged. For another
   * language, the message names that language's types and limits.
   */
  const valueError = (value: unknown, declaredType: string): string | null => {
    const typeSpec = parseTypeAnnotation(declaredType);
    const validationResult = validateValueAgainstType(value, typeSpec as TypeSpec);
    const language = typedLanguage();
    if (language) {
      return typedValueError(value, declaredType, language, validationResult.valid);
    }
    return validationResult.valid ? null : (validationResult.error ?? null);
  };

  /**
   * Convert typed text by its declared type. Java and C also take their own
   * array literals ({1, 2}), next to the JSON form ([1, 2]).
   */
  const convertValue = (rawValue: string, declaredType: string): unknown => {
    const language = typedLanguage();
    const isArrayLiteral =
      rawValue.trim().startsWith('{') && normalizePrimitiveType(declaredType) !== 'str';
    if (language && isArrayLiteral) {
      const node = parseCFamilyLiteral(rawValue, language);
      if (node) {return toValue(node);}
    }
    return convertWithDeclaredType(rawValue, declaredType);
  };

  const forgetServerErrors = (testCase: TestCaseDisplay): void => {
    const index = testCases.value.indexOf(testCase);
    if (index !== -1 && serverErrors.value[index]) {
      const next = { ...serverErrors.value };
      delete next[index];
      serverErrors.value = next;
    }
  };

  /**
   * Check if tests can be run
   */
  const canTest = computed<boolean>(() => {
    return testCases.value.length > 0 && testCases.value.every(tc => !tc.error);
  });

  /**
   * Get reason why tests cannot be run
   */
  const canTestReason = computed<string | null>(() => {
    if (testCases.value.length === 0) {
      return 'Add at least one test case';
    }
    if (testCases.value.some(tc => tc.error)) {
      return 'Fix test case errors first';
    }
    return null;
  });

  /**
   * Add a new test case with specified number of input fields.
   * @param inputCount - Number of input fields based on function parameters (default 0)
   */
  const addTestCase = (inputCount: number = 0): void => {
    testCases.value.push({
      inputs: new Array(inputCount).fill(''),
      expected_output: '',
      description: '',
      is_hidden: false,
      is_sample: false,
      order: testCases.value.length,
      error: null,
    });
  };

  /**
   * Remove a test case by index
   */
  const removeTestCase = (index: number): void => {
    testCases.value.splice(index, 1);
    // Server messages name tests by position, which has now changed.
    serverErrors.value = {};
    // Reorder remaining test cases
    testCases.value.forEach((tc, i) => {
      tc.order = i;
    });
  };

  /** The stored values from `index` on are at another position now. */
  const markMoved = (testCase: TestCaseDisplay, index: number): void => {
    testCase.stored?.inputs.slice(index).forEach(value => {
      if (value) {value.moved = true;}
    });
  };

  const insertInput = (index: number): void => {
    testCases.value.forEach(tc => {
      const inputs = tc.inputs ?? (tc.inputs = []);
      while (inputs.length < index) {inputs.push('');}
      inputs.splice(index, 0, '');
      markMoved(tc, index);
      tc.stored?.inputs.splice(index, 0, null);
    });
    serverErrors.value = {};
  };

  const removeInput = (index: number): void => {
    testCases.value.forEach(tc => {
      markMoved(tc, index);
      tc.inputs?.splice(index, 1);
      tc.stored?.inputs.splice(index, 1);
    });
    serverErrors.value = {};
  };

  /**
   * Set all test cases (direct assignment)
   */
  const setTestCases = (cases: TestCaseDisplay[]): void => {
    testCases.value = cases;
  };

  /**
   * Load test cases from backend format.
   * Converts backend format to display format and sets the state.
   */
  const loadFromBackend = (
    backendCases: TestCaseDisplay[],
    functionParameters: Parameters = [],
    returnType = 'Any',
  ): void => {
    serverErrors.value = {};
    testCases.value = convertFromBackend(backendCases, functionParameters, returnType);
  };

  // ===== Parameter Methods =====

  /**
   * Get parameter value for display
   */
  const getParameterDisplayValue = (testCase: TestCaseDisplay, paramIndex: number): string => {
    if (!testCase.inputs || paramIndex >= testCase.inputs.length) {
      return '';
    }
    return String(testCase.inputs[paramIndex] ?? '');
  };

  /**
   * Update parameter value
   */
  const updateParameterValue = (
    testCase: TestCaseDisplay,
    paramIndex: number,
    value: string
  ): void => {
    if (!testCase.inputs) {
      testCase.inputs = [];
    }
    while (testCase.inputs.length <= paramIndex) {
      testCase.inputs.push('');
    }
    testCase.inputs[paramIndex] = value;
    if (testCase.stored) {testCase.stored.inputs[paramIndex] = null;}
    forgetServerErrors(testCase);
  };

  /**
   * Get validation error for a parameter
   */
  const getParameterValidationError = (
    testCase: TestCaseDisplay,
    paramIndex: number,
    functionParameters: Parameters
  ): string | null => {
    if (!testCase.inputs || paramIndex >= testCase.inputs.length) {
      return null;
    }

    const rawString = String(testCase.inputs[paramIndex] || '');
    const expectedType = functionParameters[paramIndex]?.type;

    if (!expectedType || expectedType === 'Any' || !rawString.trim()) {
      return null;
    }

    try {
      // Convert using the declared type so the value we validate matches the
      // value convertForBackend will actually send (see #136).
      const convertedValue = convertValue(rawString, expectedType);
      return valueError(convertedValue, expectedType);
    } catch {
      return t('admin.editors.testCasesValidation.invalidInputFormat');
    }
  };

  /**
   * Get detected type for a parameter
   */
  const getParameterDetectedType = (testCase: TestCaseDisplay, paramIndex: number): string => {
    if (!testCase.inputs || paramIndex >= testCase.inputs.length) {
      return 'Any';
    }

    const rawString = String(testCase.inputs[paramIndex] || '');
    if (!rawString.trim()) {
      return 'Any';
    }

    const typeInfo = autoDetectTypeFromInput(rawString);
    return typeInfo.annotation;
  };

  /**
   * Get CSS class for type badge
   */
  const getTypeClass = (detectedType: string, hasError = false): string => {
    if (hasError) {return 'type-error';}

    const baseType = detectedType.toLowerCase().split('[')[0];

    if (['int', 'float'].includes(baseType)) {return 'type-number';}
    if (baseType === 'str') {return 'type-string';}
    if (baseType === 'bool') {return 'type-boolean';}
    if (['list', 'dict', 'tuple', 'set'].includes(baseType)) {return 'type-collection';}
    if (baseType === 'none') {return 'type-none';}
    if (baseType === 'invalid') {return 'type-invalid';}
    if (baseType === 'optional') {return 'type-optional';}

    return 'type-any';
  };

  /**
   * Get CSS class for parameter type badge
   */
  const getParameterTypeClass = (
    testCase: TestCaseDisplay,
    paramIndex: number,
    functionParameters: Parameters
  ): string => {
    const detectedType = getParameterDetectedType(testCase, paramIndex);
    const hasError = !!getParameterValidationError(testCase, paramIndex, functionParameters);
    return getTypeClass(detectedType, hasError);
  };

  /**
   * Get type info tooltip for parameter
   */
  const getParameterTypeInfo = (
    testCase: TestCaseDisplay,
    paramIndex: number,
    functionParameters: Parameters
  ): string => {
    const detectedType = getParameterDetectedType(testCase, paramIndex);
    const expectedType = functionParameters[paramIndex]?.type || 'Any';
    const error = getParameterValidationError(testCase, paramIndex, functionParameters);

    if (error) {return error;}
    return `Detected: ${detectedType} | Expected: ${getTypeLabel(expectedType)}`;
  };

  /**
   * Get placeholder for parameter input
   */
  const getParameterPlaceholder = (type: string): string => {
    return typedLanguage() ? valuePlaceholder(type) : getPlaceholderForType(type);
  };

  /**
   * A declared type as the problem's language writes it (unchanged for the
   * default language).
   */
  const getTypeLabel = (type: string): string => {
    const language = typedLanguage();
    return language ? signatureTypeLabel(type, language) : type;
  };

  const showsDetectedType = (): boolean => typedLanguage() === null;

  /**
   * A backend value as editable text. Python as before (True, None); other
   * languages write booleans and null in lower case (true, null), as their
   * own literals and JSON do.
   */
  const formatForInput = (value: unknown): string => {
    if (typedLanguage()) {
      if (value === null || value === undefined) {return 'null';}
      if (typeof value === 'boolean') {return value ? 'true' : 'false';}
    }
    return formatValueForInput(value);
  };

  // ===== Output Methods =====

  /**
   * Get expected output display value
   */
  const getExpectedDisplay = (testCase: TestCaseDisplay): string => {
    return String(testCase.expected_output ?? '');
  };

  /**
   * Update expected output
   */
  const updateExpected = (testCase: TestCaseDisplay, value: string): void => {
    testCase.expected_output = value;
    if (testCase.stored) {testCase.stored.expected_output = null;}
    forgetServerErrors(testCase);
  };

  /**
   * Get validation error for output
   */
  const getOutputValidationError = (
    testCase: TestCaseDisplay,
    returnType: string
  ): string | null => {
    const rawString = String(testCase.expected_output || '');

    if (!returnType || returnType === 'Any' || !rawString.trim()) {
      return null;
    }

    try {
      // Convert using the declared return type so validation matches what
      // convertForBackend will send (see #136).
      const convertedValue = convertValue(rawString, returnType);
      return valueError(convertedValue, returnType);
    } catch {
      return t('admin.editors.testCasesValidation.invalidInputFormat');
    }
  };

  /**
   * Get detected type for output
   */
  const getOutputDetectedType = (testCase: TestCaseDisplay): string => {
    const rawString = String(testCase.expected_output || '');
    if (!rawString.trim()) {
      return 'Any';
    }

    const typeInfo = autoDetectTypeFromInput(rawString);
    return typeInfo.annotation;
  };

  /**
   * Get CSS class for output type badge
   */
  const getOutputTypeClass = (testCase: TestCaseDisplay, returnType: string): string => {
    const detectedType = getOutputDetectedType(testCase);
    const hasError = !!getOutputValidationError(testCase, returnType);
    return getTypeClass(detectedType, hasError);
  };

  /**
   * Get type info tooltip for output
   */
  const getOutputTypeInfo = (testCase: TestCaseDisplay, returnType: string): string => {
    const detectedType = getOutputDetectedType(testCase);
    const error = getOutputValidationError(testCase, returnType);

    if (error) {return error;}
    return `Detected: ${detectedType} | Expected: ${getTypeLabel(returnType)}`;
  };

  /**
   * Get placeholder for output input
   */
  const getOutputPlaceholder = (returnType: string): string => {
    return typedLanguage() ? valuePlaceholder(returnType) : getPlaceholderForType(returnType);
  };

  // ===== Server Validation Errors =====

  const setServerErrors = (messages: readonly string[]): string[] => {
    const { byIndex, unmatched } = groupTestCaseMessages(messages);
    serverErrors.value = byIndex;
    return unmatched;
  };

  const clearServerErrors = (): void => {
    serverErrors.value = {};
  };

  const getServerErrors = (index: number): string[] => {
    return serverErrors.value[index] ?? [];
  };

  // ===== Test Result Methods =====

  /**
   * Check if test at index passed
   */
  const isTestPassed = (index: number, testResults: TestExecutionResult | null): boolean => {
    if (!testResults?.results || index >= testResults.results.length) {
      return false;
    }
    return testResults.results[index]?.isSuccessful === true;
  };

  /**
   * Check if test at index failed
   */
  const isTestFailed = (index: number, testResults: TestExecutionResult | null): boolean => {
    if (!testResults?.results || index >= testResults.results.length) {
      return false;
    }
    return testResults.results[index]?.isSuccessful === false;
  };

  /**
   * Get CSS class for test status
   */
  const getStatusClass = (index: number, testResults: TestExecutionResult | null): string => {
    if (isTestPassed(index, testResults)) {return 'status-passed';}
    if (isTestFailed(index, testResults)) {return 'status-failed';}
    return '';
  };

  /**
   * Get status text for test
   */
  const getStatusText = (index: number, testResults: TestExecutionResult | null): string => {
    if (isTestPassed(index, testResults)) {return 'Passed';}
    if (isTestFailed(index, testResults)) {return 'Failed';}
    return '';
  };

  // ===== Conversion Methods =====

  /**
   * Whether the stored value stays: the author did not edit it, and it is still
   * read as the same type. The text in the field cannot tell every value (None
   * and "None" in a str, 2 and 2.0), so an unedited one is not read from it.
   */
  const isKept = (
    stored: StoredTestValue | null | undefined,
    declaredType: string,
  ): stored is StoredTestValue =>
    !!stored && stored.type === declaredType && stored.language === typedLanguage();

  const isStoredInput: UseTestCasesReturn['isStoredInput'] = (testCase, paramIndex, declaredType) =>
    isKept(testCase.stored?.inputs[paramIndex], declaredType);

  const isStoredOutput: UseTestCasesReturn['isStoredOutput'] = (testCase, returnType) =>
    isKept(testCase.stored?.expected_output, returnType);

  /** The value of a field, by its declared type; an empty field is null. */
  const fieldValue = (rawValue: unknown, declaredType: string): unknown => {
    if (rawValue === null || rawValue === undefined || !String(rawValue).trim()) {
      return null;
    }
    if (typeof rawValue !== 'string') {
      return rawValue;
    }
    try {
      // Use the declared type as the authority so a str-typed argument that
      // looks numeric isn't coerced (see #136).
      return convertValue(rawValue, declaredType);
    } catch {
      return rawValue;
    }
  };

  /**
   * Convert test cases for backend API. The server updates the test case each
   * id names in place and deletes the ones not sent (#327). Every stored field
   * is sent, also the ones the editor does not show (is_hidden, is_sample; #322).
   * The values the author did not edit are named, and the server keeps its own:
   * JavaScript has no 2.0 and rounds integers above 2^53 (#328).
   */
  const convertForBackend: UseTestCasesReturn['convertForBackend'] = (
    functionParameters = [],
    returnType = 'Any',
  ) => {
    return testCases.value.map(tc => {
      const inputs = tc.inputs || [];
      const typeOf = (i: number): string => functionParameters[i]?.type ?? 'Any';
      const storedInput = (i: number): StoredTestValue | null => {
        const stored = tc.stored?.inputs[i];
        return isKept(stored, typeOf(i)) ? stored : null;
      };
      const keptInputs = inputs
        .map((_, i) => i)
        .filter(i => {
          const stored = storedInput(i);
          return stored !== null && !stored.moved;
        });
      const storedOutput = tc.stored?.expected_output;
      const keepsOutput = isKept(storedOutput, returnType);

      return {
        inputs: inputs.map((rawValue, i) => {
          const stored = storedInput(i);
          return stored ? stored.value : fieldValue(rawValue, typeOf(i));
        }),
        expected_output: keepsOutput
          ? storedOutput.value
          : fieldValue(tc.expected_output, returnType),
        description: tc.description || '',
        is_hidden: tc.is_hidden,
        is_sample: tc.is_sample,
        order: Number(tc.order) || 0,
        ...(tc.id === undefined ? {} : {
          id: tc.id,
          kept_inputs: keptInputs,
          kept_expected_output: keepsOutput,
        }),
      };
    });
  };

  /**
   * Convert backend test cases for editing
   */
  const convertFromBackend = (
    backendCases: TestCaseDisplay[],
    functionParameters: Parameters = [],
    returnType = 'Any',
  ): TestCaseDisplay[] => {
    if (!Array.isArray(backendCases)) {
      return [];
    }
    const language = typedLanguage();
    return backendCases.map(tc => ({
      ...tc,
      inputs: (tc.inputs || []).map(value => formatForInput(value)),
      expected_output: formatForInput(tc.expected_output),
      error: null,
      stored: {
        inputs: (tc.inputs || []).map((value, i) => ({
          value, type: functionParameters[i]?.type ?? 'Any', language,
        })),
        expected_output: { value: tc.expected_output, type: returnType, language },
      },
    }));
  };

  return {
    testCases,
    canTest,
    canTestReason,
    addTestCase,
    removeTestCase,
    insertInput,
    removeInput,
    isStoredInput,
    isStoredOutput,
    formatForInput,
    setTestCases,
    loadFromBackend,
    getParameterDisplayValue,
    updateParameterValue,
    getParameterValidationError,
    getParameterDetectedType,
    getParameterTypeClass,
    getParameterTypeInfo,
    getParameterPlaceholder,
    getExpectedDisplay,
    updateExpected,
    getOutputValidationError,
    getOutputDetectedType,
    getOutputTypeClass,
    getOutputTypeInfo,
    getOutputPlaceholder,
    isTestPassed,
    isTestFailed,
    getStatusClass,
    getStatusText,
    convertForBackend,
    convertFromBackend,
    getTypeClass,
    getTypeLabel,
    showsDetectedType,
    serverErrors,
    setServerErrors,
    clearServerErrors,
    getServerErrors,
  };
};
