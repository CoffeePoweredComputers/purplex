/**
 * useProbeConfig - Base composable for probe configuration shared by
 * Probeable Code and Probeable Spec problem types.
 *
 * Every limit is on the questions, never on submissions, and always refills:
 * - explore: unlimited (the default)
 * - timed: up to max_probes, one comes back every refill_seconds
 * - cooldown: up to max_probes, cooldown_attempts submissions give
 *   cooldown_refill back
 *
 * probe_first_reminder asks for one confirmation when a student submits
 * without a new question; it never refuses.
 *
 * default_probe is the question the student's box starts with.
 */

import { computed, type ComputedRef, type DeepReadonly, reactive, readonly } from 'vue';
import { useI18n } from 'vue-i18n';
import { type ArgValuesOptions, useArgValues, type UseArgValuesReturn } from './useArgValues';

// ===== TYPES =====

export type ProbeMode = 'explore' | 'timed' | 'cooldown';

export interface ProbeConfig {
  probe_mode: ProbeMode;
  max_probes: number;
  refill_seconds: number;
  cooldown_attempts: number;
  cooldown_refill: number;
  probe_first_reminder: boolean;
  /** Parameter name to value; null uses the first sample test case */
  default_probe: Record<string, unknown> | null;
}

/** The settings kept as they are; default_probe is kept as the text typed. */
type ProbeRules = Omit<ProbeConfig, 'default_probe'>;

/** The settings that are a number, NaN while the field is empty. */
export type ProbeLimit = 'max_probes' | 'refill_seconds' | 'cooldown_attempts' | 'cooldown_refill';

/** Settings as a problem in the database may still hold them. */
export type StoredProbeConfig = Partial<Omit<ProbeConfig, 'probe_mode'>> & {
  probe_mode?: string;
};

export interface UseProbeConfigReturn {
  /** Readonly probe config */
  config: DeepReadonly<ProbeRules>;
  /** Probe mode: explore, timed, or cooldown */
  probeMode: ComputedRef<ProbeMode>;
  /** Whether to remind students to ask before they submit */
  probeFirstReminder: ComputedRef<boolean>;
  /** The question students see first; blank for the first example test */
  defaultQuestion: UseArgValuesReturn;
  /** The limits of the mode in use, and what is wrong with them */
  limits: ComputedRef<{ field: ProbeLimit; value: number; error: string | null }[]>;

  /** Set probe mode */
  setProbeMode: (mode: ProbeMode) => void;
  /** Set a limit; out of bounds is kept and reported, not changed */
  setLimit: (field: ProbeLimit, value: number) => void;
  /** Turn the reminder on or off */
  setProbeFirstReminder: (on: boolean) => void;

  /** Load config from problem data */
  loadConfig: (config: StoredProbeConfig | null | undefined) => void;
  /**
   * Get config for API; default_probe only once it changed. A limit the mode
   * does not use is not on the page, so a bad value there is not sent: the
   * stored one is.
   */
  getConfigForApi: () => ProbeRules & Partial<Pick<ProbeConfig, 'default_probe'>>;
  /** The settings as sent are now the stored ones */
  markSaved: () => void;
  /** Reset to initial state */
  reset: () => void;
}

// ===== CONSTANTS =====

/** Same bounds as purplex/problems_app/probe_modes.py */
export const REFILL_SECONDS_MIN = 10;
export const REFILL_SECONDS_MAX = 1800;

const DEFAULTS: Readonly<ProbeRules> = {
  probe_mode: 'explore',
  max_probes: 10,
  refill_seconds: 60,
  cooldown_attempts: 3,
  cooldown_refill: 5,
  probe_first_reminder: false,
};

export const PROBE_MODES: readonly ProbeMode[] = ['explore', 'timed', 'cooldown'];

/** The limits each mode uses. */
const LIMITS: Readonly<Record<ProbeMode, readonly ProbeLimit[]>> = {
  explore: [],
  timed: ['max_probes', 'refill_seconds'],
  cooldown: ['max_probes', 'cooldown_attempts', 'cooldown_refill'],
};

// ===== COMPOSABLE =====

export const useProbeConfig = (options: ArgValuesOptions = {}): UseProbeConfigReturn => {
  const { t } = useI18n();
  const state = reactive<ProbeRules>({ ...DEFAULTS });
  /** The limits as last loaded or saved */
  const stored = reactive<Pick<ProbeRules, ProbeLimit>>({ ...DEFAULTS });
  const defaultQuestion = useArgValues(options);

  const limitError = (field: ProbeLimit, value: number): string | null => {
    if (field === 'refill_seconds') {
      return value >= REFILL_SECONDS_MIN && value <= REFILL_SECONDS_MAX ? null : t(
        'admin.authoring.probes.between', { min: REFILL_SECONDS_MIN, max: REFILL_SECONDS_MAX },
      );
    }
    return value >= 1 ? null : t('admin.authoring.probes.atLeast', { min: 1 });
  };

  const limitToSend = (field: ProbeLimit): number =>
    !LIMITS[state.probe_mode].includes(field) && limitError(field, state[field])
      ? stored[field]
      : state[field];

  const limitsToSend = (): Pick<ProbeRules, ProbeLimit> => ({
    max_probes: limitToSend('max_probes'),
    refill_seconds: limitToSend('refill_seconds'),
    cooldown_attempts: limitToSend('cooldown_attempts'),
    cooldown_refill: limitToSend('cooldown_refill'),
  });

  const loadConfig = (config: StoredProbeConfig | null | undefined): void => {
    // A mode this editor does not know (the removed "block") is unlimited
    state.probe_mode = PROBE_MODES.find(known => known === config?.probe_mode) ?? DEFAULTS.probe_mode;
    state.max_probes = config?.max_probes ?? DEFAULTS.max_probes;
    state.refill_seconds = config?.refill_seconds ?? DEFAULTS.refill_seconds;
    state.cooldown_attempts = config?.cooldown_attempts ?? DEFAULTS.cooldown_attempts;
    state.cooldown_refill = config?.cooldown_refill ?? DEFAULTS.cooldown_refill;
    state.probe_first_reminder = config?.probe_first_reminder ?? DEFAULTS.probe_first_reminder;
    const { max_probes, refill_seconds, cooldown_attempts, cooldown_refill } = state;
    Object.assign(stored, { max_probes, refill_seconds, cooldown_attempts, cooldown_refill });
    defaultQuestion.load(config?.default_probe);
  };

  return {
    config: readonly(state),
    probeMode: computed(() => state.probe_mode),
    probeFirstReminder: computed(() => state.probe_first_reminder),
    defaultQuestion,
    limits: computed(() => LIMITS[state.probe_mode].map(field => ({
      field, value: state[field], error: limitError(field, state[field]),
    }))),
    setProbeMode: (value) => { state.probe_mode = value; },
    setLimit: (field, value) => { state[field] = Math.floor(value); },
    setProbeFirstReminder: (on) => { state.probe_first_reminder = on; },
    loadConfig,
    getConfigForApi: () => ({
      ...state,
      ...limitsToSend(),
      ...(defaultQuestion.isChanged.value ? { default_probe: defaultQuestion.value.value } : {}),
    }),
    markSaved: () => { Object.assign(stored, limitsToSend()); },
    reset: () => loadConfig(null),
  };
};
