/**
 * Problem Type Handlers Registry
 *
 * Maps problem types to their load/save handlers.
 * This eliminates manual if/else chains in useProblemEditor and ensures
 * all problem types are properly wired up.
 */

import type { ProblemDetailed } from '@/types';
import type { UseMcqOptionsReturn } from './useMcqOptions';
import type { PromptConfig, UsePromptConfigReturn } from './usePromptConfig';
import type { UseDebugFixConfigReturn } from './useDebugFixConfig';
import type { UseProbeableCodeConfigReturn } from './useProbeableCodeConfig';
import type { UseProbeableSpecConfigReturn } from './useProbeableSpecConfig';
import type { UseRefuteConfigReturn } from './useRefuteConfig';
import type { UseSegmentationReturn } from './useSegmentation';

// ===== TYPES =====

/**
 * Bundle of composables passed to type handlers.
 * Only includes composables that handle type-specific data.
 */
export interface ComposableBundle {
  mcqOptions: UseMcqOptionsReturn;
  promptConfig: UsePromptConfigReturn;
  debugFixConfig: UseDebugFixConfigReturn;
  probeableCodeConfig: UseProbeableCodeConfigReturn;
  probeableSpecConfig: UseProbeableSpecConfigReturn;
  refuteConfig: UseRefuteConfigReturn;
  segmentation: UseSegmentationReturn;
}

/**
 * Handler for a specific problem type.
 * Each handler knows how to load and save its type-specific data.
 */
export interface ProblemTypeHandler {
  /** Load type-specific data from backend response into composables */
  load: (data: ProblemDetailed, composables: ComposableBundle) => void;
  /** Get type-specific data from composables for save payload */
  save: (composables: ComposableBundle) => Record<string, unknown>;
}

// ===== REGISTRY =====

/**
 * Registry mapping problem types to their handlers.
 * Add new problem types here to wire them into load/save.
 */
export const problemTypeHandlers: Record<string, ProblemTypeHandler> = {
  mcq: {
    load: (data, c) => c.mcqOptions.load(data),
    save: (c) => ({ ...c.mcqOptions.getFieldsForApi() }),
  },

  eipl: {
    load: (data, c) => c.segmentation.loadFromProblem(data),
    save: (c) => ({ ...c.segmentation.getFieldsForApi() }),
  },

  prompt: {
    load: (data, c) => c.promptConfig.loadConfig(data as Partial<PromptConfig>),
    save: (c) => ({ ...c.promptConfig.getConfigForApi() }),
  },

  debug_fix: {
    load: (data, c) => {
      c.debugFixConfig.loadConfig({
        buggy_code: data.buggy_code || '',
        bug_hints: data.bug_hints || [],
      });
    },
    save: (c) => ({ ...c.debugFixConfig.getConfigForApi() }),
  },

  probeable_code: {
    load: (data, c) => {
      if (data.probe_mode !== undefined) {
        c.probeableCodeConfig.loadConfig({
          probe_mode: data.probe_mode,
          max_probes: data.max_probes,
          refill_seconds: data.refill_seconds,
          cooldown_attempts: data.cooldown_attempts,
          cooldown_refill: data.cooldown_refill,
          probe_first_reminder: data.probe_first_reminder,
          default_probe: data.default_probe,
        });
      }
    },
    save: (c) => ({ ...c.probeableCodeConfig.getConfigForApi() }),
  },

  probeable_spec: {
    load: (data, c) => {
      // Probe config
      if (data.probe_mode !== undefined) {
        c.probeableSpecConfig.loadConfig({
          probe_mode: data.probe_mode,
          max_probes: data.max_probes,
          refill_seconds: data.refill_seconds,
          cooldown_attempts: data.cooldown_attempts,
          cooldown_refill: data.cooldown_refill,
          probe_first_reminder: data.probe_first_reminder,
          default_probe: data.default_probe,
        });
      }
      // Segmentation config (probeable_spec also supports segmentation)
      c.segmentation.loadFromProblem(data);
    },
    save: (c) => ({
      ...c.probeableSpecConfig.getConfigForApi(),
      ...c.segmentation.getFieldsForApi(),
    }),
  },

  refute: {
    load: (data, c) => {
      c.refuteConfig.loadConfig({
        claim_text: data.claim_text || '',
        claim_predicate: data.claim_predicate || '',
        expected_counterexample: data.expected_counterexample,
      });
    },
    save: (c) => ({ ...c.refuteConfig.getConfigForApi() }),
  },
};
