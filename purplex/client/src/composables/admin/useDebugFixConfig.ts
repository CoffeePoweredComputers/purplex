/**
 * useDebugFixConfig - Manages Debug Fix problem configuration.
 *
 * This composable handles the configuration for debug_fix-type problems:
 * - buggyCode: The intentionally buggy code students see initially
 * - bugHints: Progressive hints array [{ level: 1, text: "Check line 5" }]
 *
 * Note: reference_solution and function_signature are handled by the main form composable
 * since they are inherited from SpecProblem (shared with eipl, refute, etc.)
 */

import { computed, type ComputedRef, type DeepReadonly, reactive, readonly, ref } from 'vue';

// ===== TYPES =====

export interface BugHint {
  level: 1 | 2 | 3;
  text: string;
}

export interface DebugFixConfig {
  buggy_code: string;
  bug_hints: BugHint[];
}

export interface UseDebugFixConfigReturn {
  /** Readonly debug fix config */
  config: DeepReadonly<DebugFixConfig>;
  /** Buggy code (what student sees initially) */
  buggyCode: ComputedRef<string>;
  /** Progressive hints array */
  bugHints: ComputedRef<BugHint[]>;
  /** Whether config has buggy code */
  hasBuggyCode: ComputedRef<boolean>;
  /** Whether buggy code differs from reference solution */
  codesDiffer: (referenceSolution: string) => boolean;

  /** Set buggy code */
  setBuggyCode: (code: string) => void;
  /** Add an empty bug hint, for the author to write */
  addHint: () => void;
  /** Whether the author changed the hints since they were loaded */
  hintsEdited: ComputedRef<boolean>;
  /** Remove a bug hint by index */
  removeHint: (index: number) => void;
  /** Update a bug hint */
  updateHint: (index: number, hint: Partial<BugHint>) => void;
  /** Reorder hints by level */
  sortHintsByLevel: () => void;
  /** Load config from problem data */
  loadConfig: (config: Partial<DebugFixConfig> | null | undefined) => void;
  /** Get config for API */
  getConfigForApi: () => DebugFixConfig;
  /** Reset to initial state */
  reset: () => void;
}

// ===== COMPOSABLE =====

export const useDebugFixConfig = (): UseDebugFixConfigReturn => {
  const state = reactive<DebugFixConfig>({
    buggy_code: '',
    bug_hints: [],
  });

  // The hints as the server sent them, and the state they were loaded into
  const stored = ref<{ hints: BugHint[]; loadedAs: string }>({ hints: [], loadedAs: '[]' });

  // ===== Computed =====

  const buggyCode = computed(() => state.buggy_code);
  const bugHints = computed(() => state.bug_hints);

  const hasBuggyCode = computed(() => state.buggy_code.trim().length > 0);

  const hintsEdited = computed(() => JSON.stringify(state.bug_hints) !== stored.value.loadedAs);

  // ===== Methods =====

  const codesDiffer = (referenceSolution: string): boolean => {
    const buggy = state.buggy_code.trim();
    const reference = (referenceSolution || '').trim();
    return buggy !== reference;
  };

  const setBuggyCode = (code: string): void => {
    state.buggy_code = code;
  };

  const addHint = (): void => {
    state.bug_hints.push({ level: 1, text: '' });
  };

  const removeHint = (index: number): void => {
    if (index >= 0 && index < state.bug_hints.length) {
      state.bug_hints.splice(index, 1);
    }
  };

  const updateHint = (index: number, hint: Partial<BugHint>): void => {
    if (index >= 0 && index < state.bug_hints.length) {
      if (hint.level !== undefined) {
        state.bug_hints[index].level = hint.level;
      }
      if (hint.text !== undefined) {
        state.bug_hints[index].text = hint.text;
      }
    }
  };

  const sortHintsByLevel = (): void => {
    state.bug_hints.sort((a, b) => a.level - b.level);
  };

  const loadConfig = (config: Partial<DebugFixConfig> | null | undefined): void => {
    if (!config) {
      reset();
      return;
    }

    state.buggy_code = config.buggy_code || '';

    // Load hints, ensuring proper structure
    if (Array.isArray(config.bug_hints)) {
      state.bug_hints = config.bug_hints.map(h => ({
        level: (h.level >= 1 && h.level <= 3 ? h.level : 1) as 1 | 2 | 3,
        text: h.text || '',
      }));
    } else {
      state.bug_hints = [];
    }
    stored.value = {
      hints: Array.isArray(config.bug_hints) ? config.bug_hints : [],
      loadedAs: JSON.stringify(state.bug_hints),
    };
  };

  const getConfigForApi = (): DebugFixConfig => {
    return {
      buggy_code: state.buggy_code,
      // As stored until the author changes one
      bug_hints: hintsEdited.value
        ? state.bug_hints.map(h => ({ level: h.level, text: h.text.trim() }))
        : stored.value.hints,
    };
  };

  const reset = (): void => {
    state.buggy_code = '';
    state.bug_hints = [];
    stored.value = { hints: [], loadedAs: '[]' };
  };

  return {
    config: readonly(state),
    buggyCode,
    bugHints,
    hasBuggyCode,
    codesDiffer,
    setBuggyCode,
    addHint,
    hintsEdited,
    removeHint,
    updateHint,
    sortHintsByLevel,
    loadConfig,
    getConfigForApi,
    reset,
  };
};
