/**
 * useProbeableCodeConfig - Manages Probeable Code problem configuration.
 *
 * This composable is the base useProbeConfig under the type's own name.
 *
 * Note: reference_solution and function_signature are handled by the main form
 * composable since they are inherited from SpecProblem (shared with eipl, refute, etc.)
 */

import type { ArgValuesOptions } from './useArgValues';
import { type ProbeConfig, useProbeConfig, type UseProbeConfigReturn } from './useProbeConfig';

// Same settings and API as the base composable
export type ProbeableCodeConfig = ProbeConfig;
export type UseProbeableCodeConfigReturn = UseProbeConfigReturn;

export const useProbeableCodeConfig = (
  options?: ArgValuesOptions,
): UseProbeableCodeConfigReturn => useProbeConfig(options);
