/**
 * useProbeableSpecConfig - Manages Probeable Spec problem configuration.
 *
 * Probeable Spec combines:
 * - Probe configuration (like Probeable Code) - student asks the client questions
 * - Segmentation analysis (like EiPL) - student writes a specification
 *
 * This composable is the base useProbeConfig under the type's own name.
 *
 * Note: Segmentation config is handled separately by useSegmentation composable.
 * This composable focuses on probe-specific settings for the Probeable Spec type.
 *
 * reference_solution and function_signature are handled by the main form
 * composable since they are inherited from SpecProblem.
 */

import {
  type ProbeConfig,
  type ProbeConfigOptions,
  useProbeConfig,
  type UseProbeConfigReturn,
} from './useProbeConfig';

// Same settings and API as the base composable
export type ProbeableSpecConfig = ProbeConfig;
export type UseProbeableSpecConfigReturn = UseProbeConfigReturn;

export const useProbeableSpecConfig = (
  options?: ProbeConfigOptions,
): UseProbeableSpecConfigReturn => useProbeConfig(options);
