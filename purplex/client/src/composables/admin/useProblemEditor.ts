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
import type { ProblemDetailed, ProblemType, TestExecutionResult } from '@/types';
import { problemService } from '@/services/problemService';
import type { ContentApiService } from '@/services/contentService';
import { log } from '@/utils/logger';
import { parseDefSignature, renderSignature } from '../../utils/signatureForm';
import {
  commentLine,
  DEFAULT_PROGRAMMING_LANGUAGE,
  getLanguageInfo,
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
   * Placeholder for the code editors: a starter function with the rendered
   * signature for a language other than Python ('' for Python).
   */
  codePlaceholder: ComputedRef<string>;

  // High-level operations
  loadProblem: (slug: string) => Promise<void>;
  saveProblem: () => Promise<ProblemDetailed>;
  testProblem: () => Promise<TestExecutionResult | undefined>;
  loadActivityTypes: () => Promise<void>;

  // Utility
  shouldShowSection: (section: string) => boolean;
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
  const testCases = useTestCases({ language: programmingLanguage });
  const hints = useHintsConfig();
  const mcqOptions = useMcqOptions();
  const segmentation = useSegmentation();
  const categories = useCategoryManager();
  const promptConfig = usePromptConfig();
  const editorSettings = useEditorSettings();
  const refuteConfig = useRefuteConfig();
  const debugFixConfig = useDebugFixConfig();
  const probeableCodeConfig = useProbeableCodeConfig();
  const probeableSpecConfig = useProbeableSpecConfig();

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

  const codePlaceholder = computed(() => {
    if (isDefaultLanguage.value) {return '';}
    const supported = getLanguageInfo(languageKey.value)?.signature_types ?? [];
    const rendered = renderSignature(
      parseDefSignature(form.form.function_signature),
      languageKey.value,
      supported,
    );
    if (!rendered) {return '';}
    const comment = commentLine(languageKey.value, t('admin.editors.signatureForm.starterComment'));
    return `${rendered} {\n    ${comment}\n}`;
  });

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

  const extractFunctionName = (): string => {
    // A Python name comes from the reference solution's def line; another
    // language's code has none, so its name comes from the signature form.
    if (!isDefaultLanguage.value) {
      return signature.extractFunctionName(form.form.function_signature);
    }
    return signature.extractFunctionName(form.form.reference_solution);
  };

  /**
   * Put the server's field messages from a failed save where the instructor
   * edits them: the language next to the selector, test case messages next
   * to the test case they name.
   */
  const applyServerErrors = (error: unknown): void => {
    const details = (error as { details?: unknown } | null)?.details;
    if (!details || typeof details !== 'object') {return;}
    const fields = details as Record<string, unknown>;
    const asMessages = (value: unknown): string[] =>
      Array.isArray(value) ? value.map(String) : typeof value === 'string' ? [value] : [];
    const languageMessages = asMessages(fields.programming_language);
    languageError.value = languageMessages.length > 0 ? languageMessages.join(' ') : null;
    testCases.setServerErrors(asMessages(fields.test_cases));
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
      languageError.value = null;

      // Load test cases via their composable (single source of truth)
      testCases.loadFromBackend(problemData.test_cases || []);

      // Load type-specific data via registry
      const typeHandler = problemTypeHandlers[problemData.problem_type];
      if (typeHandler) {
        typeHandler.load(problemData, composables);
      }

      // Load hints (use injected API if available for instructor context)
      if (api?.getProblemHints) {
        try {
          const hintsData = await api.getProblemHints(slug);
          hints.setHints(hintsData);
        } catch {
          // Hints may not exist yet for new problems
          hints.reset();
        }
      } else {
        await hints.load(slug);
      }

      // Load categories
      categories.setSelectedIds(normalized.category_ids);

      // Set current slug
      currentSlug.value = slug;

      // Parse function signature
      signature.parse(normalized.function_signature);
    });
  };

  // ===== Save Problem =====

  const saveProblem = (): Promise<ProblemDetailed> => {
    return ui.executeAction('save problem', async () => {
      // Get handler config for this problem type (used for capability checks)
      const config = typeConfig.value;

      // Build problem data with universal fields
      const problemData: Record<string, unknown> = {
        title: form.getApiSafeString(form.form.title),
        description: form.getApiSafeString(form.form.description),
        difficulty: form.form.difficulty,
        problem_type: form.form.problem_type,
        category_ids: categories.selectedIds.value,
        function_name: extractFunctionName() || '',
        function_signature: form.form.function_signature || '',
        reference_solution: form.getApiSafeString(form.form.reference_solution),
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

      // Save - use injected API if provided
      let savedProblem: ProblemDetailed;
      languageError.value = null;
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
        applyServerErrors(error);
        throw error;
      }

      // Update form with saved data
      const normalized = form.normalizeFromLoad(savedProblem);
      form.setForm(normalized);
      programmingLanguage.value = savedProblem.programming_language ?? null;
      savedLanguage.value = programmingLanguage.value;

      // Reload test cases from saved data
      testCases.loadFromBackend(savedProblem.test_cases || []);

      // Save hints (for both new and existing problems)
      if (currentSlug.value) {
        // Use injected API if available (instructor context),
        // otherwise fall back to problemService (admin context)
        if (api) {
          const hintsArray = hints.getHintsArray();
          log.info('Saving hints', { slug: currentSlug.value, vf_enabled: hintsArray.find(h => h.type === 'variable_fade')?.is_enabled });
          await api.updateHints(currentSlug.value, hintsArray);
        } else {
          await hints.save(currentSlug.value);
        }
      }

      return savedProblem;
    }, isEditing.value ? 'Problem updated successfully' : 'Problem created successfully');
  };

  // ===== Test Problem =====

  const testProblem = (): Promise<TestExecutionResult | undefined> => {
    return ui.executeAction('test problem', async () => {
      const testData = {
        title: form.form.title,
        description: '',
        function_name: extractFunctionName(),
        reference_solution: form.form.reference_solution,
        test_cases: testCases.convertForBackend(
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
      const results = api
        ? await api.testProblem(testData)
        : await problemService.testProblem(testData);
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

    // Editing state
    currentSlug,
    isEditing,
    programmingLanguage,
    languageKey,
    isDefaultLanguage,
    setProgrammingLanguage,
    changeProblemType,
    languageError,
    codePlaceholder,

    // High-level operations
    loadProblem,
    saveProblem,
    testProblem,
    loadActivityTypes,

    // Utility
    shouldShowSection,
    extractFunctionName,
    reset,
  };
};
