/**
 * useSegmentation - Manages segmentation configuration for EiPL and Probeable
 * Spec problems.
 *
 * This composable handles the segmentation analysis configuration including:
 * - Enable/disable segmentation
 * - Threshold setting (number of segments for "good" vs "needs work")
 * - Example segments for relational and multi-structural responses
 */

import { computed, type ComputedRef, type DeepReadonly, reactive, readonly, shallowRef } from 'vue';
import type { ProblemDetailed } from '@/types';

// ===== TYPES =====

/**
 * Segmentation example using parallel arrays format (matches backend)
 * - segments: array of text descriptions
 * - code_lines: array of line number arrays (parallel to segments)
 */
export interface SegmentationExample {
  prompt: string;
  segments: string[];
  code_lines: number[][];
}

export interface SegmentationConfig {
  enabled: boolean;
  threshold: number;  // Internal state only - NOT sent in formatForApi()
  examples: {
    relational: SegmentationExample;
    multi_structural: SegmentationExample;
  };
}

/**
 * API output format for segmentation config.
 * Note: threshold is NOT included here - it's saved separately via segmentation_threshold DB field.
 */
export interface SegmentationConfigApi {
  enabled: boolean;
  examples: {
    relational: SegmentationExample;
    multi_structural: SegmentationExample;
  };
}

/** The problem fields that hold the comprehension levels (EiPL, Probeable Spec). */
export interface SegmentationFields {
  segmentation_config: SegmentationConfigApi;
  segmentation_threshold: number;
  requires_highlevel_comprehension: boolean;
}

export type SegmentationExampleName = 'relational' | 'multi_structural';

export interface UseSegmentationReturn {
  /** Readonly segmentation config */
  config: DeepReadonly<SegmentationConfig>;
  /** Whether segmentation is enabled */
  isEnabled: ComputedRef<boolean>;
  /** Current threshold */
  threshold: ComputedRef<number>;
  /** Relational example segments (text array) */
  relationalSegments: ComputedRef<string[]>;
  /** Relational example code lines (parallel array) */
  relationalCodeLines: ComputedRef<number[][]>;
  /** Multi-structural example segments (text array) */
  multiStructuralSegments: ComputedRef<string[]>;
  /** Multi-structural example code lines (parallel array) */
  multiStructuralCodeLines: ComputedRef<number[][]>;

  /** Set enabled state */
  setEnabled: (enabled: boolean) => void;
  /** Set threshold */
  setThreshold: (threshold: number) => void;
  /** Set relational prompt */
  setRelationalPrompt: (prompt: string) => void;
  /** Set multi-structural prompt */
  setMultiStructuralPrompt: (prompt: string) => void;

  /** Add a relational segment */
  addRelationalSegment: () => void;
  /** Remove a relational segment */
  removeRelationalSegment: (index: number) => void;
  /** Update relational segment text */
  updateRelationalSegmentText: (index: number, text: string) => void;
  /** Update relational segment code lines */
  updateRelationalSegmentCodeLines: (index: number, codeLines: number[]) => void;

  /** Add a multi-structural segment */
  addMultiStructuralSegment: () => void;
  /** Remove a multi-structural segment */
  removeMultiStructuralSegment: (index: number) => void;
  /** Update multi-structural segment text */
  updateMultiStructuralSegmentText: (index: number, text: string) => void;
  /** Update multi-structural segment code lines */
  updateMultiStructuralSegmentCodeLines: (index: number, codeLines: number[]) => void;

  /** The code lines of a segment as the author is typing them, or as stored */
  codeLinesText: (example: SegmentationExampleName, index: number) => string;
  /** Set a segment's code lines from text; text that names no lines is kept as typed */
  setCodeLinesText: (example: SegmentationExampleName, index: number, text: string) => void;
  /** Write a segment's code lines the short way ("1-3") once the author leaves the field */
  settleCodeLinesText: (example: SegmentationExampleName, index: number) => void;
  /** Texts that name no lines, so are not in the config: what the author must correct */
  invalidCodeLines: ComputedRef<{ example: SegmentationExampleName; index: number; text: string }[]>;

  /** Whether the levels are the author's own: a new problem's, or changed ones */
  isEdited: ComputedRef<boolean>;

  /** Validate line range string */
  validateLineRange: (input: string) => boolean;
  /** Parse line range string to array */
  parseLineRange: (input: string) => number[];
  /** Format array to line range string */
  formatLineRange: (lines: number[]) => string;

  /** Load config from problem data */
  loadConfig: (config: SegmentationConfig | null | undefined) => void;
  /** Format config for API (threshold excluded - saved via separate DB field) */
  formatForApi: () => SegmentationConfigApi;
  /** Load the comprehension levels of a stored problem */
  loadFromProblem: (problem: ProblemDetailed) => void;
  /** The problem fields to save: as stored until the author changes something */
  getFieldsForApi: () => SegmentationFields;
  /** Reset to initial state */
  reset: () => void;
}

// ===== INITIAL STATE =====

const createInitialState = (): SegmentationConfig => ({
  enabled: false,
  threshold: 3,
  examples: {
    relational: {
      prompt: '',
      segments: [],
      code_lines: [],
    },
    multi_structural: {
      prompt: '',
      segments: [],
      code_lines: [],
    },
  },
});

// ===== COMPOSABLE =====

export const useSegmentation = (): UseSegmentationReturn => {
  const state = reactive<SegmentationConfig>(createInitialState());
  // The fields as the server sent them, and the state they were loaded into
  const stored = shallowRef<{ fields: SegmentationFields; loadedAs: string } | null>(null);

  // What the author is typing in a segment's code lines, parallel to code_lines
  const lineTexts = reactive<Record<SegmentationExampleName, (string | undefined)[]>>({
    relational: [], multi_structural: [],
  });

  // ===== Computed =====

  const isEnabled = computed(() => state.enabled);
  const threshold = computed(() => state.threshold);
  const relationalSegments = computed(() => state.examples.relational.segments);
  const relationalCodeLines = computed(() => state.examples.relational.code_lines);
  const multiStructuralSegments = computed(() => state.examples.multi_structural.segments);
  const multiStructuralCodeLines = computed(() => state.examples.multi_structural.code_lines);

  // ===== Basic Setters =====

  const setEnabled = (enabled: boolean): void => {
    state.enabled = enabled;
  };

  const setThreshold = (threshold: number): void => {
    state.threshold = Math.max(1, Math.min(10, threshold));
  };

  const setRelationalPrompt = (prompt: string): void => {
    state.examples.relational.prompt = prompt;
  };

  const setMultiStructuralPrompt = (prompt: string): void => {
    state.examples.multi_structural.prompt = prompt;
  };

  // ===== Relational Segments =====

  const addRelationalSegment = (): void => {
    state.examples.relational.segments.push('');
    state.examples.relational.code_lines.push([]);
  };

  const removeRelationalSegment = (index: number): void => {
    state.examples.relational.segments.splice(index, 1);
    state.examples.relational.code_lines.splice(index, 1);
    lineTexts.relational.splice(index, 1);
  };

  const updateRelationalSegmentText = (index: number, text: string): void => {
    if (index >= 0 && index < state.examples.relational.segments.length) {
      state.examples.relational.segments[index] = text;
    }
  };

  const updateRelationalSegmentCodeLines = (index: number, codeLines: number[]): void => {
    if (index >= 0 && index < state.examples.relational.code_lines.length) {
      state.examples.relational.code_lines[index] = codeLines;
    }
  };

  // ===== Multi-Structural Segments =====

  const addMultiStructuralSegment = (): void => {
    state.examples.multi_structural.segments.push('');
    state.examples.multi_structural.code_lines.push([]);
  };

  const removeMultiStructuralSegment = (index: number): void => {
    state.examples.multi_structural.segments.splice(index, 1);
    state.examples.multi_structural.code_lines.splice(index, 1);
    lineTexts.multi_structural.splice(index, 1);
  };

  const updateMultiStructuralSegmentText = (index: number, text: string): void => {
    if (index >= 0 && index < state.examples.multi_structural.segments.length) {
      state.examples.multi_structural.segments[index] = text;
    }
  };

  const updateMultiStructuralSegmentCodeLines = (index: number, codeLines: number[]): void => {
    if (index >= 0 && index < state.examples.multi_structural.code_lines.length) {
      state.examples.multi_structural.code_lines[index] = codeLines;
    }
  };

  // ===== Line Range Utilities =====

  /**
   * Validate line range string (e.g., "1-3" or "1,2,3" or "1")
   */
  const validateLineRange = (input: string): boolean => {
    if (!input.trim()) {return true;} // Empty is valid
    return /^(\d+(-\d+)?)(,\s*\d+(-\d+)?)*$/.test(input.trim());
  };

  /**
   * Parse line range string to array of line numbers
   */
  const parseLineRange = (input: string): number[] => {
    if (!input.trim()) {return [];}

    const lines: number[] = [];
    const parts = input.split(',').map(p => p.trim());

    for (const part of parts) {
      if (part.includes('-')) {
        const [start, end] = part.split('-').map(n => parseInt(n, 10));
        for (let i = start; i <= end; i++) {
          if (!lines.includes(i)) {lines.push(i);}
        }
      } else {
        const num = parseInt(part, 10);
        if (!isNaN(num) && !lines.includes(num)) {
          lines.push(num);
        }
      }
    }

    return lines.sort((a, b) => a - b);
  };

  /**
   * Format array of line numbers to compact string
   */
  const formatLineRange = (lines: number[]): string => {
    if (!lines || !lines.length) {return '';}

    const sorted = [...lines].sort((a, b) => a - b);
    const ranges: string[] = [];
    let start = sorted[0];
    let end = sorted[0];

    for (let i = 1; i <= sorted.length; i++) {
      if (sorted[i] === end + 1) {
        end = sorted[i];
      } else {
        ranges.push(start === end ? String(start) : `${start}-${end}`);
        start = sorted[i];
        end = sorted[i];
      }
    }

    return ranges.join(', ');
  };

  /** Text that names lines, or nothing; "5-2" has the form but names none. */
  const namesLines = (text: string): boolean =>
    !text.trim() || (validateLineRange(text) && parseLineRange(text).length > 0);

  const codeLinesText: UseSegmentationReturn['codeLinesText'] = (example, index) =>
    lineTexts[example][index] ?? formatLineRange(state.examples[example].code_lines[index] ?? []);

  const setCodeLinesText: UseSegmentationReturn['setCodeLinesText'] = (example, index, text) => {
    lineTexts[example][index] = text;
    if (namesLines(text)) {
      state.examples[example].code_lines[index] = parseLineRange(text);
    }
  };

  const settleCodeLinesText: UseSegmentationReturn['settleCodeLinesText'] = (example, index) => {
    const text = lineTexts[example][index];
    if (text !== undefined && namesLines(text)) {
      lineTexts[example][index] = undefined;
    }
  };

  const invalidCodeLines = computed(() =>
    (['relational', 'multi_structural'] as const).flatMap(example =>
      // Array.from: a segment without typed text leaves a hole
      Array.from(lineTexts[example], (text, index) => ({ example, index, text: text ?? '' }))
        .filter(({ text }) => !namesLines(text)))
  );

  // ===== Persistence =====

  const loadConfig = (config: SegmentationConfig | null | undefined): void => {
    reset();
    if (!config) {
      return;
    }

    state.enabled = config.enabled ?? false;
    state.threshold = config.threshold ?? 3;

    // Load examples directly - format now matches backend (parallel arrays)
    if (config.examples) {
      const rel = config.examples.relational;
      state.examples.relational = {
        prompt: rel?.prompt ?? '',
        segments: Array.isArray(rel?.segments) ? [...rel.segments] : [],
        code_lines: Array.isArray(rel?.code_lines) ? rel.code_lines.map(lines => [...lines]) : [],
      };

      const multi = config.examples.multi_structural;
      state.examples.multi_structural = {
        prompt: multi?.prompt ?? '',
        segments: Array.isArray(multi?.segments) ? [...multi.segments] : [],
        code_lines: Array.isArray(multi?.code_lines) ? multi.code_lines.map(lines => [...lines]) : [],
      };
    }
  };

  /**
   * Format config for API.
   * Always returns a valid config object (never null) to avoid backend validation errors.
   * When disabled, returns a minimal config with enabled: false.
   *
   * Note: threshold is NOT included in the output - it's saved via the separate
   * segmentation_threshold DB field (handled by problemTypeHandlers.ts).
   */
  const formatForApi = (): SegmentationConfigApi => {
    // Filter out empty segments and their corresponding code_lines
    const filterExample = (example: SegmentationExample): SegmentationExample => {
      const filteredSegments: string[] = [];
      const filteredCodeLines: number[][] = [];

      example.segments.forEach((text, idx) => {
        if (text.trim()) {
          filteredSegments.push(text);
          filteredCodeLines.push(example.code_lines[idx] || []);
        }
      });

      return {
        prompt: example.prompt,
        segments: filteredSegments,
        code_lines: filteredCodeLines,
      };
    };

    // Always return a valid config object (threshold excluded - saved via DB field)
    return {
      enabled: state.enabled,
      examples: state.enabled ? {
        relational: filterExample(state.examples.relational),
        multi_structural: filterExample(state.examples.multi_structural),
      } : {
        // Return empty but valid structure when disabled
        relational: { prompt: '', segments: [], code_lines: [] },
        multi_structural: { prompt: '', segments: [], code_lines: [] },
      },
    };
  };

  const loadFromProblem = (problem: ProblemDetailed): void => {
    loadConfig(problem.segmentation_config as SegmentationConfig | undefined);
    // The server decides whether the levels are on: a config without "enabled"
    // uses the default of the problem type.
    state.enabled = problem.segmentation_enabled ?? state.enabled;
    // 0 is graded as 2 (SpecProblem.get_segmentation_threshold)
    state.threshold = (problem.segmentation_threshold ?? state.threshold) || 2;
    if (problem.segmentation_config) {
      stored.value = {
        fields: {
          segmentation_config: problem.segmentation_config as SegmentationConfigApi,
          segmentation_threshold: problem.segmentation_threshold ?? state.threshold,
          requires_highlevel_comprehension:
            problem.requires_highlevel_comprehension ?? state.enabled,
        },
        loadedAs: JSON.stringify(state),
      };
    }
  };

  const isEdited = computed(() => JSON.stringify(state) !== stored.value?.loadedAs);

  const getFieldsForApi = (): SegmentationFields => {
    if (stored.value && !isEdited.value) {
      return stored.value.fields;
    }
    return {
      // Settings the editor does not show (feedback_messages) are kept
      segmentation_config: { ...stored.value?.fields.segmentation_config, ...formatForApi() },
      segmentation_threshold: state.threshold,
      requires_highlevel_comprehension: state.enabled,
    };
  };

  const reset = (): void => {
    const initial = createInitialState();
    Object.assign(state, initial);
    Object.assign(lineTexts, { relational: [], multi_structural: [] });
    stored.value = null;
  };

  return {
    config: readonly(state),
    isEnabled,
    threshold,
    relationalSegments,
    relationalCodeLines,
    multiStructuralSegments,
    multiStructuralCodeLines,
    setEnabled,
    setThreshold,
    setRelationalPrompt,
    setMultiStructuralPrompt,
    addRelationalSegment,
    removeRelationalSegment,
    updateRelationalSegmentText,
    updateRelationalSegmentCodeLines,
    addMultiStructuralSegment,
    removeMultiStructuralSegment,
    updateMultiStructuralSegmentText,
    updateMultiStructuralSegmentCodeLines,
    codeLinesText,
    setCodeLinesText,
    settleCodeLinesText,
    invalidCodeLines,
    isEdited,
    validateLineRange,
    parseLineRange,
    formatLineRange,
    loadConfig,
    formatForApi,
    loadFromProblem,
    getFieldsForApi,
    reset,
  };
};
