/**
 * useProblemEditor - Orchestrator composable for the problem editor.
 *
 * This composable wires together all feature composables and provides
 * the unified API for problem editors across different roles (admin, instructor).
 *
 * It handles:
 * - Coordinating state between composables
 * - High-level operations (load, save, test)
 * - Activity type configuration from /api/activity-types/
 *
 * Supports API injection for role-aware usage:
 * - Default: Uses admin problemService (backwards compatible)
 * - With api option: Uses provided ContentApiService (for instructor, etc.)
 */

import { computed, type ComputedRef, type Ref, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import axios from 'axios';
import type { AuthoringDeclaration } from '../../components/admin/authoring/types';
import type {
  ClaimCheckResult,
  ProblemDetailed,
  ProblemType,
  TestExecutionResult,
  TestProblemRequest,
} from '@/types';
import { problemService } from '@/services/problemService';
import type { ContentApiService } from '@/services/contentService';
import { log } from '@/utils/logger';
import { starterFunction } from '../../utils/signatureForm';
import {
  DEFAULT_PROGRAMMING_LANGUAGE,
  languagesForProblemType,
  resolveLanguageKey,
} from '../useProgrammingLanguages';

// Import feature composables
import { useProblemForm, type UseProblemFormReturn } from './useProblemForm';
import { useUIState, type UseUIStateReturn } from './useUIState';
import { useFunctionSignature, type UseFunctionSignatureReturn } from './useFunctionSignature';
import { useTestCases, type UseTestCasesReturn } from './useTestCases';
import { useHintsConfig, type UseHintsConfigReturn } from './useHintsConfig';
import { useMcqOptions, type UseMcqOptionsReturn } from './useMcqOptions';
import { useSegmentation, type UseSegmentationReturn } from './useSegmentation';
import { useCategoryManager, type UseCategoryManagerReturn } from './useCategoryManager';
import { usePromptConfig, type UsePromptConfigReturn } from './usePromptConfig';
import { useEditorSettings, type UseEditorSettingsReturn } from './useEditorSettings';
import { useRefuteConfig, type UseRefuteConfigReturn } from './useRefuteConfig';
import { useDebugFixConfig, type UseDebugFixConfigReturn } from './useDebugFixConfig';
import { useProbeableCodeConfig, type UseProbeableCodeConfigReturn } from './useProbeableCodeConfig';
import { useProbeableSpecConfig, type UseProbeableSpecConfigReturn } from './useProbeableSpecConfig';
import { type ComposableBundle, problemTypeHandlers } from './problemTypeHandlers';

// ===== TYPES =====

export interface ActivityTypeConfig {
  type: string;
  label: string;
  has_pipeline: boolean;
  admin_config?: {
    hidden_sections?: string[];
    required_fields?: string[];
    optional_fields?: string[];
    type_specific_section?: string | null;
    supports?: Record<string, boolean>;
  };
  /** The type's authoring panel; absent from the offline fallback list */
  authoring?: AuthoringDeclaration;
}

export interface UseProblemEditorReturn {
  // Feature composables
  form: UseProblemFormReturn;
  ui: UseUIStateReturn;
  signature: UseFunctionSignatureReturn;
  testCases: UseTestCasesReturn;
  hints: UseHintsConfigReturn;
  mcqOptions: UseMcqOptionsReturn;
  segmentation: UseSegmentationReturn;
  categories: UseCategoryManagerReturn;
  promptConfig: UsePromptConfigReturn;
  editorSettings: UseEditorSettingsReturn;
  refuteConfig: UseRefuteConfigReturn;
  debugFixConfig: UseDebugFixConfigReturn;
  probeableCodeConfig: UseProbeableCodeConfigReturn;
  probeableSpecConfig: UseProbeableSpecConfigReturn;

  // Activity type state
  availableTypes: Ref<ActivityTypeConfig[]>;
  loadingTypes: Ref<boolean>;
  typeConfig: ComputedRef<ActivityTypeConfig['admin_config'] | undefined>;
  /** What the problem's type declares about its authoring panel */
  declaration: ComputedRef<AuthoringDeclaration | undefined>;

  // Editing state
  currentSlug: Ref<string | null>;
  isEditing: ComputedRef<boolean>;
  /**
   * Programming language of the problem: as the server reports it for a
   * loaded problem, or as chosen in the language selector (null for a new
   * problem: the default language). Change it with setProgrammingLanguage.
   */
  programmingLanguage: Ref<string | null>;
  /** The problem's language key (the default language when unset) */
  languageKey: ComputedRef<string>;
  /** Whether the problem is in the default language (Python) */
  isDefaultLanguage: ComputedRef<boolean>;
  /** Choose the problem's language (null = the default language) */
  setProgrammingLanguage: (language: string | null) => void;
  /**
   * Change a new problem's type; a language the new type does not support
   * goes back to the default language.
   */
  changeProblemType: (problemType: string) => void;
  /** The server's message about the language from the last failed save */
  languageError: Ref<string | null>;
  /**
   * The server's messages from the last failed save, per field of the payload,
   * each until the author changes that field
   */
  serverErrors: ComputedRef<Record<string, string[]>>;
  /**
   * Whether the signature is the author's own: a new problem's, or one that
   * was changed (or read in another language) since the problem was loaded
   */
  isSignatureEdited: ComputedRef<boolean>;
  /** Whether the hints are the author's own: a new problem's, or changed ones */
  areHintsEdited: ComputedRef<boolean>;
  /**
   * Placeholder for the code editors: a starter function with the rendered
   * signature for a language other than Python ('' for Python).
   */
  codePlaceholder: ComputedRef<string>;

  // High-level operations
  loadProblem: (slug: string) => Promise<void>;
  saveProblem: () => Promise<ProblemDetailed>;
  testProblem: () => Promise<TestExecutionResult | undefined>;
  /** Run code against test cases: by default the reference solution and all of them */
  runCode: (run?: { code?: string; testCases?: object[] }) => Promise<TestExecutionResult>;
  /** Call the reference solution with `inputs` and evaluate the claim's predicate */
  checkClaim: (inputs: Record<string, unknown>) => Promise<ClaimCheckResult>;
  /** What a save sends for the problem */
  buildPayload: () => Record<string, unknown>;
  /**
   * Everything a save would send and every text that is not a value yet, to
   * compare with an earlier one for unsaved changes
   */
  snapshot: () => string;
  loadActivityTypes: () => Promise<void>;

  // Utility
  shouldShowSection: (section: string) => boolean;
  /** The function of the reference solution that tests and calls run */
  extractFunctionName: () => string;
  reset: () => void;
}

// ===== OPTIONS =====

export interface UseProblemEditorOptions {
  /**
   * Optional API service for role-aware content management.
   * If not provided, defaults to admin problemService.
   */
  api?: ContentApiService;
}

// ===== COMPOSABLE =====

export const useProblemEditor = (options?: UseProblemEditorOptions): UseProblemEditorReturn => {
  const { t } = useI18n();
  // Use provided API or default to admin service
  const api = options?.api;
  // Initialize feature composables
  const form = useProblemForm();
  const ui = useUIState();
  const signature = useFunctionSignature();
  // Programming language of the problem (null = default language)
  const programmingLanguage = ref<string | null>(null);
  // Language as last loaded or saved, to tell whether it changed
  const savedLanguage = ref<string | null>(null);
  const languageError = ref<string | null>(null);
  // Signature and hints as last loaded or saved (null for a new problem)
  const savedSignature = ref<string | null>(null);
  const savedHints = ref<string | null>(null);
  // Function name and reference solution as last loaded or saved
  const savedFunction = ref<{ name: string; reference: string } | null>(null);
  // The last failed save: the server's messages, and the values they are about
  const failedSave = ref<{
    messages: Record<string, string[]>;
    values: Record<string, unknown>;
  } | null>(null);
  const testCases = useTestCases({ language: programmingLanguage });
  const hints = useHintsConfig();
  const mcqOptions = useMcqOptions();
  const segmentation = useSegmentation();
  const categories = useCategoryManager();
  const promptConfig = usePromptConfig();
  const editorSettings = useEditorSettings();
  const debugFixConfig = useDebugFixConfig();
  // What the values of a call are written in
  const callContext = {
    signature: () => form.form.function_signature || '',
    language: () => programmingLanguage.value,
  };
  const probeableCodeConfig = useProbeableCodeConfig(callContext);
  const probeableSpecConfig = useProbeableSpecConfig(callContext);
  const refuteConfig = useRefuteConfig(callContext);

  // Bundle of type-specific composables for registry handlers
  const composables: ComposableBundle = {
    mcqOptions,
    promptConfig,
    debugFixConfig,
    probeableCodeConfig,
    probeableSpecConfig,
    refuteConfig,
    segmentation,
  };

  // Activity type state
  const availableTypes = ref<ActivityTypeConfig[]>([]);
  const loadingTypes = ref(false);

  // Current problem slug
  const currentSlug = ref<string | null>(null);

  // ===== Computed =====

  const isEditing = computed(() => currentSlug.value !== null);

  const languageKey = computed(() => resolveLanguageKey(programmingLanguage.value));

  const isDefaultLanguage = computed(
    () => languageKey.value === DEFAULT_PROGRAMMING_LANGUAGE
  );

  const codePlaceholder = computed(() =>
    starterFunction(
      form.form.function_signature,
      languageKey.value,
      t('admin.editors.signatureForm.starterComment'),
    )
  );

  const setProgrammingLanguage = (language: string | null): void => {
    programmingLanguage.value = language;
    languageError.value = null;
  };

  const changeProblemType = (problemType: string): void => {
    form.updateField('problem_type', problemType as ProblemType);
    // A type that does not support the chosen language goes back to the
    // default language.
    if (
      programmingLanguage.value !== null &&
      !languagesForProblemType(problemType).includes(languageKey.value)
    ) {
      setProgrammingLanguage(null);
    }
  };

  const typeConfig = computed(() => {
    const currentType = availableTypes.value.find(
      t => t.type === form.form.problem_type
    );
    return currentType?.admin_config;
  });

  const declaration = computed(() =>
    availableTypes.value.find(type => type.type === form.form.problem_type)?.authoring
  );

  /** Hints have their own request; a type without a hints tab leaves them alone. */
  const authorsHints = (): boolean =>
    !declaration.value || declaration.value.tabs.some(tab => tab.section === 'hints');

  const isSignatureEdited = computed(() =>
    savedSignature.value === null ||
    form.form.function_signature !== savedSignature.value ||
    languageKey.value !== resolveLanguageKey(savedLanguage.value)
  );

  const areHintsEdited = computed(() =>
    savedHints.value === null || JSON.stringify(hints.getHintsArray()) !== savedHints.value
  );

  // ===== Watch for signature changes =====

  watch(
    () => form.form.function_signature,
    (newSignature) => {
      signature.parse(newSignature);
    },
    { immediate: true }
  );

  // ===== Activity Types =====

  const loadActivityTypes = async (): Promise<void> => {
    loadingTypes.value = true;
    try {
      const response = await axios.get('/api/activity-types/');
      availableTypes.value = response.data.types || [];
    } catch (error) {
      log.error('Failed to load activity types', error);
      // Fallback to default types
      availableTypes.value = [
        { type: 'mcq', label: t('admin.problems.activityTypes.mcq'), has_pipeline: true },
        { type: 'eipl', label: t('admin.problems.activityTypes.eipl'), has_pipeline: true },
        { type: 'prompt', label: t('admin.problems.activityTypes.prompt'), has_pipeline: true },
        { type: 'debug_fix', label: t('admin.problems.activityTypes.debug_fix'), has_pipeline: true },
        { type: 'probeable_code', label: t('admin.problems.activityTypes.probeable_code'), has_pipeline: true },
        { type: 'probeable_spec', label: t('admin.problems.activityTypes.probeable_spec'), has_pipeline: true },
        { type: 'refute', label: t('admin.problems.activityTypes.refute'), has_pipeline: true },
      ];
    } finally {
      loadingTypes.value = false;
    }
  };

  // ===== Section Visibility =====

  const shouldShowSection = (section: string): boolean => {
    const hiddenSections = typeConfig.value?.hidden_sections || [];
    return !hiddenSections.includes(section);
  };

  // ===== Extract Function Name =====

  /** The stored name, while the signature and the reference are as stored. */
  const keptFunctionName = (): string => {
    const saved = savedFunction.value;
    const isUnedited = !isSignatureEdited.value &&
      saved?.reference === form.form.reference_solution;
    return isUnedited ? saved?.name ?? '' : '';
  };

  const extractFunctionName = (): string => {
    const declared = signature.extractFunctionName(form.form.function_signature);
    // Java and C code has no def line to read a name from
    if (!isDefaultLanguage.value) {
      return declared;
    }
    // The reference may define helpers, also above the function students write.
    // A name it does not define cannot be run.
    const code = form.form.reference_solution;
    const defined = [...code.matchAll(/^[ \t]*(?:async[ \t]+)?def\s+(\w+)\s*\(/gm)]
      .map(match => match[1]);
    return [keptFunctionName(), declared, savedFunction.value?.name]
      .find(name => name && defined.includes(name))
      ?? signature.extractFunctionName(code);
  };

  /**
   * The name to store. Students' code is graded by it, so an unedited Python
   * problem keeps its own, also one that the reference does not define.
   */
  const functionNameToSave = (): string =>
    (isDefaultLanguage.value && keptFunctionName()) || extractFunctionName();

  /**
   * Put the server's field messages from a failed save where the instructor
   * edits them: the language next to the selector, test case messages next
   * to the test case they name, any other one with its field.
   */
  const applyServerErrors = (error: unknown, payload: Record<string, unknown>): void => {
    const details = (error as { details?: unknown } | null)?.details;
    if (!details || typeof details !== 'object') {return;}
    const messages: Record<string, string[]> = {};
    for (const [field, value] of Object.entries(details)) {
      if (Array.isArray(value)) {
        messages[field] = value.map(item => typeof item === 'string' ? item : JSON.stringify(item));
      } else if (typeof value === 'string' && field in payload) {
        messages[field] = [value];
      }
    }
    languageError.value = messages.programming_language?.join(' ') ?? null;
    messages.test_cases = testCases.setServerErrors(messages.test_cases ?? []);
    // A copy: the payload shares its arrays with the form
    failedSave.value = { messages, values: JSON.parse(JSON.stringify(payload)) };
  };

  const serverErrors = computed(() => {
    const failed = failedSave.value;
    if (!failed) {return {};}
    const now = buildPayload();
    return Object.fromEntries(Object.entries(failed.messages).filter(([field, messages]) =>
      messages.length > 0 && JSON.stringify(now[field]) === JSON.stringify(failed.values[field])
    ));
  });

  /** Load a problem's test cases (their composable owns them) under its signature. */
  const loadTestCases = (problem: ProblemDetailed, functionSignature: string): void => {
    signature.parse(functionSignature);
    testCases.loadFromBackend(
      problem.test_cases || [],
      signature.functionParameters.value,
      signature.returnType.value,
    );
  };

  // ===== Load Problem =====

  const loadProblem = (slug: string): Promise<void> => {
    return ui.executeAction('load problem', async () => {
      // Use injected API if provided, otherwise fall back to problemService
      const problemData = api
        ? await api.getProblem(slug)
        : await problemService.loadProblem(slug);

      // Normalize and set form data (universal metadata)
      const normalized = form.normalizeFromLoad(problemData);
      form.setForm(normalized);
      programmingLanguage.value = problemData.programming_language ?? null;
      savedLanguage.value = programmingLanguage.value;
      savedSignature.value = normalized.function_signature;
      savedFunction.value = {
        name: problemData.function_name ?? '', reference: normalized.reference_solution,
      };
      languageError.value = null;
      failedSave.value = null;

      loadTestCases(problemData, normalized.function_signature);

      // Load type-specific data via registry
      const typeHandler = problemTypeHandlers[problemData.problem_type];
      if (typeHandler) {
        typeHandler.load(problemData, composables);
      }

      // Load hints (use injected API if available for instructor context)
      // The server sends every type, also for a problem without hints. A failed
      // request fails the load: saving would overwrite hints nobody saw.
      hints.reset();
      if (authorsHints()) {
        if (api?.getProblemHints) {
          hints.setHints(await api.getProblemHints(slug));
        } else {
          await hints.load(slug);
        }
      }
      savedHints.value = JSON.stringify(hints.getHintsArray());

      // Load categories
      categories.setSelectedIds(normalized.category_ids);

      // Set current slug
      currentSlug.value = slug;
    });
  };

  // ===== Save Problem =====

  const buildPayload = (): Record<string, unknown> => {
    // Get handler config for this problem type (used for capability checks)
    const config = typeConfig.value;

    // Build problem data with universal fields
    const problemData: Record<string, unknown> = {
      title: form.getApiSafeString(form.form.title),
      description: form.getApiSafeString(form.form.description),
      difficulty: form.form.difficulty,
      problem_type: form.form.problem_type,
      category_ids: categories.selectedIds.value,
      function_name: functionNameToSave(),
      function_signature: form.form.function_signature || '',
      // As typed: a final newline belongs to the code
      reference_solution: form.form.reference_solution,
      tags: form.form.tags,
    };

    // The language is sent when it is not the default or when the
    // instructor changed it, so a Python problem's payload is unchanged.
    const language = programmingLanguage.value;
    if (language !== null && (language !== DEFAULT_PROGRAMMING_LANGUAGE || language !== savedLanguage.value)) {
      problemData.programming_language = language;
    }

    // Test cases - use composable's conversion (single source of truth).
    // Pass the declared signature so values are converted against the author's
    // declared types, not guessed from text (see #136).
    if (config?.supports?.test_cases !== false) {
      problemData.test_cases = testCases.convertForBackend(
        signature.functionParameters.value,
        signature.returnType.value,
      );
    }

    // Type-specific data via registry
    const typeHandler = problemTypeHandlers[form.form.problem_type];
    if (typeHandler) {
      Object.assign(problemData, typeHandler.save(composables));
    }

    return problemData;
  };

  const snapshot = (): string => JSON.stringify({
    problem: buildPayload(),
    hints: authorsHints() ? hints.getHintsArray() : null,
    // As typed: a value that cannot be read is sent as something else, or not
    typed: [
      testCases.testCases.value.map(tc => [tc.inputs, tc.expected_output]),
      segmentation.invalidCodeLines.value,
      [probeableCodeConfig.defaultQuestion, probeableSpecConfig.defaultQuestion, refuteConfig.counterexample]
        .map(call => call.cells.value),
    ],
  });

  const saveProblem = (): Promise<ProblemDetailed> => {
    return ui.executeAction('save problem', async () => {
      const problemData = buildPayload();

      // Save - use injected API if provided
      let savedProblem: ProblemDetailed;
      languageError.value = null;
      failedSave.value = null;
      testCases.clearServerErrors();
      try {
        if (isEditing.value && currentSlug.value) {
          savedProblem = api
            ? await api.updateProblem(currentSlug.value, problemData) as ProblemDetailed
            : await problemService.updateProblem(currentSlug.value, problemData);
        } else {
          savedProblem = api
            ? await api.createProblem(problemData) as ProblemDetailed
            : await problemService.createProblem(problemData);
          currentSlug.value = savedProblem.slug;
        }
      } catch (error) {
        applyServerErrors(error, problemData);
        throw error;
      }

      // Update form with saved data
      const normalized = form.normalizeFromLoad(savedProblem);
      form.setForm(normalized);
      programmingLanguage.value = savedProblem.programming_language ?? null;
      savedLanguage.value = programmingLanguage.value;
      savedSignature.value = normalized.function_signature;
      savedFunction.value = {
        name: savedProblem.function_name ?? '', reference: normalized.reference_solution,
      };

      loadTestCases(savedProblem, normalized.function_signature);
      [refuteConfig, probeableCodeConfig, probeableSpecConfig].forEach(config => config.markSaved());

      // Save hints (for both new and existing problems)
      if (currentSlug.value && authorsHints()) {
        // Use injected API if available (instructor context),
        // otherwise fall back to problemService (admin context)
        if (api) {
          const hintsArray = hints.getHintsArray();
          log.info('Saving hints', { slug: currentSlug.value, vf_enabled: hintsArray.find(h => h.type === 'variable_fade')?.is_enabled });
          await api.updateHints(currentSlug.value, hintsArray);
        } else {
          await hints.save(currentSlug.value);
        }
        savedHints.value = JSON.stringify(hints.getHintsArray());
      }

      return savedProblem;
    }, isEditing.value ? 'Problem updated successfully' : 'Problem created successfully');
  };

  // ===== Test Problem =====

  const runCode: UseProblemEditorReturn['runCode'] = (run = {}) => {
    const testData = {
      title: form.form.title,
      description: '',
      function_name: extractFunctionName(),
      reference_solution: run.code ?? form.form.reference_solution,
      test_cases: run.testCases ?? testCases.convertForBackend(
        signature.functionParameters.value,
        signature.returnType.value,
      ),
      // Another language's code runs against its signature.
      ...(isDefaultLanguage.value ? {} : {
        programming_language: languageKey.value,
        function_signature: form.form.function_signature,
      }),
    };

    // Use injected API if provided
    return api ? api.testProblem(testData) : problemService.testProblem(testData as unknown as TestProblemRequest);
  };

  const checkClaim: UseProblemEditorReturn['checkClaim'] = (inputs) => {
    const data = {
      programming_language: languageKey.value,
      function_signature: form.form.function_signature,
      reference_solution: form.form.reference_solution,
      claim_predicate: refuteConfig.claimPredicate.value,
      inputs,
    };
    return api ? api.checkClaim(data) : problemService.checkClaim(data);
  };

  const testProblem = (): Promise<TestExecutionResult | undefined> => {
    return ui.executeAction('test problem', async () => {
      const results = await runCode();
      ui.setTestResults(results);
      return results;
    });
  };

  // ===== Reset =====

  const reset = (): void => {
    form.resetForm();
    signature.reset();
    testCases.setTestCases([]);
    hints.reset();
    mcqOptions.reset();
    segmentation.reset();
    categories.reset();
    promptConfig.reset();
    editorSettings.reset();
    refuteConfig.reset();
    debugFixConfig.reset();
    probeableCodeConfig.reset();
    probeableSpecConfig.reset();
    currentSlug.value = null;
    programmingLanguage.value = null;
    savedLanguage.value = null;
    savedSignature.value = null;
    savedFunction.value = null;
    savedHints.value = null;
    failedSave.value = null;
    languageError.value = null;
    ui.clearError();
    ui.clearTestResults();
  };

  return {
    // Feature composables
    form,
    ui,
    signature,
    testCases,
    hints,
    mcqOptions,
    segmentation,
    categories,
    promptConfig,
    editorSettings,
    refuteConfig,
    debugFixConfig,
    probeableCodeConfig,
    probeableSpecConfig,

    // Activity type state
    availableTypes,
    loadingTypes,
    typeConfig,
    declaration,

    // Editing state
    currentSlug,
    isEditing,
    programmingLanguage,
    languageKey,
    isDefaultLanguage,
    setProgrammingLanguage,
    changeProblemType,
    languageError,
    serverErrors,
    isSignatureEdited,
    areHintsEdited,
    codePlaceholder,

    // High-level operations
    loadProblem,
    saveProblem,
    testProblem,
    runCode,
    checkClaim,
    buildPayload,
    snapshot,
    loadActivityTypes,

    // Utility
    shouldShowSection,
    extractFunctionName,
    reset,
  };
};
