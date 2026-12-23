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
 */

import { computed, type ComputedRef, type DeepReadonly, reactive, readonly } from 'vue';
import { useI18n } from 'vue-i18n';

// ===== TYPES =====

export type ProbeMode = 'explore' | 'timed' | 'cooldown';

export interface ProbeConfig {
  probe_mode: ProbeMode;
  max_probes: number;
  refill_seconds: number;
  cooldown_attempts: number;
  cooldown_refill: number;
  probe_first_reminder: boolean;
}

/** Settings as a problem in the database may still hold them. */
export type StoredProbeConfig = Partial<Omit<ProbeConfig, 'probe_mode'>> & {
  probe_mode?: string;
};

export interface UseProbeConfigReturn {
  /** Readonly probe config */
  config: DeepReadonly<ProbeConfig>;

  /** Probe mode: explore, timed, or cooldown */
  probeMode: ComputedRef<ProbeMode>;
  /** Questions at the start, and the most a student can have */
  maxProbes: ComputedRef<number>;
  /** Seconds until one question comes back (timed mode) */
  refillSeconds: ComputedRef<number>;
  /** Submissions before refill (cooldown mode) */
  cooldownAttempts: ComputedRef<number>;
  /** Questions given back per refill (cooldown mode) */
  cooldownRefill: ComputedRef<number>;
  /** Whether to remind students to ask before they submit */
  probeFirstReminder: ComputedRef<boolean>;

  /** Whether the timed refill field is relevant */
  showRefillSecondsField: ComputedRef<boolean>;
  /** Whether cooldown fields are relevant */
  showCooldownFields: ComputedRef<boolean>;
  /** Whether max probes field is relevant */
  showMaxProbesField: ComputedRef<boolean>;
  /** Validation error message (if any) */
  validationError: ComputedRef<string | null>;

  /** Set probe mode */
  setProbeMode: (mode: ProbeMode) => void;
  /** Set max probes */
  setMaxProbes: (count: number) => void;
  /** Set refill seconds; out of bounds is kept and reported, not changed */
  setRefillSeconds: (seconds: number) => void;
  /** Set cooldown attempts */
  setCooldownAttempts: (count: number) => void;
  /** Set cooldown refill */
  setCooldownRefill: (count: number) => void;
  /** Turn the reminder on or off */
  setProbeFirstReminder: (on: boolean) => void;

  /** Load config from problem data */
  loadConfig: (config: StoredProbeConfig | null | undefined) => void;
  /** Get config for API */
  getConfigForApi: () => ProbeConfig;
  /** Validate the configuration */
  validate: () => { valid: boolean; errors: string[] };
  /** Reset to initial state */
  reset: () => void;
}

// ===== CONSTANTS =====

/** Same bounds as purplex/problems_app/probe_modes.py */
export const REFILL_SECONDS_MIN = 10;
export const REFILL_SECONDS_MAX = 1800;

const DEFAULTS: Readonly<ProbeConfig> = {
  probe_mode: 'explore',
  max_probes: 10,
  refill_seconds: 60,
  cooldown_attempts: 3,
  cooldown_refill: 5,
  probe_first_reminder: false,
};

const mode = (value: ProbeMode) => ({
  value,
  labelKey: `admin.editors.probeSettings.modes.${value}.label`,
  descriptionKey: `admin.editors.probeSettings.modes.${value}.description`,
});

export const PROBE_MODES: { value: ProbeMode; labelKey: string; descriptionKey: string }[] = [
  mode('explore'),
  mode('timed'),
  mode('cooldown'),
];

// ===== COMPOSABLE =====

export const useProbeConfig = (): UseProbeConfigReturn => {
  const { t } = useI18n();
  const state = reactive<ProbeConfig>({ ...DEFAULTS });

  // ===== Computed =====

  const errors = computed((): string[] => {
    const found: string[] = [];
    if (state.probe_mode !== 'explore' && state.max_probes < 1) {
      found.push(t('admin.editors.probeSettings.validation.maxProbesMin'));
    }
    if (
      state.probe_mode === 'timed' &&
      (state.refill_seconds < REFILL_SECONDS_MIN || state.refill_seconds > REFILL_SECONDS_MAX)
    ) {
      found.push(t('admin.editors.probeSettings.validation.refillSecondsRange', {
        min: REFILL_SECONDS_MIN,
        max: REFILL_SECONDS_MAX,
      }));
    }
    if (state.probe_mode === 'cooldown') {
      if (state.cooldown_attempts < 1) {
        found.push(t('admin.editors.probeSettings.validation.cooldownAttemptsMin'));
      }
      if (state.cooldown_refill < 1) {
        found.push(t('admin.editors.probeSettings.validation.cooldownRefillMin'));
      }
    }
    return found;
  });

  // ===== Methods =====

  const loadConfig = (config: StoredProbeConfig | null | undefined): void => {
    const known = PROBE_MODES.find(m => m.value === config?.probe_mode);
    // A mode this editor does not know (the removed "block") is unlimited
    state.probe_mode = known?.value ?? DEFAULTS.probe_mode;
    state.max_probes = config?.max_probes ?? DEFAULTS.max_probes;
    state.refill_seconds = config?.refill_seconds ?? DEFAULTS.refill_seconds;
    state.cooldown_attempts = config?.cooldown_attempts ?? DEFAULTS.cooldown_attempts;
    state.cooldown_refill = config?.cooldown_refill ?? DEFAULTS.cooldown_refill;
    state.probe_first_reminder = config?.probe_first_reminder ?? DEFAULTS.probe_first_reminder;
  };

  return {
    config: readonly(state),
    probeMode: computed(() => state.probe_mode),
    maxProbes: computed(() => state.max_probes),
    refillSeconds: computed(() => state.refill_seconds),
    cooldownAttempts: computed(() => state.cooldown_attempts),
    cooldownRefill: computed(() => state.cooldown_refill),
    probeFirstReminder: computed(() => state.probe_first_reminder),
    showRefillSecondsField: computed(() => state.probe_mode === 'timed'),
    showCooldownFields: computed(() => state.probe_mode === 'cooldown'),
    showMaxProbesField: computed(() => state.probe_mode !== 'explore'),
    validationError: computed(() => errors.value[0] ?? null),
    setProbeMode: (value) => { state.probe_mode = value; },
    setMaxProbes: (count) => { state.max_probes = Math.max(1, Math.floor(count)); },
    setRefillSeconds: (seconds) => { state.refill_seconds = Math.floor(seconds) || 0; },
    setCooldownAttempts: (count) => { state.cooldown_attempts = Math.max(1, Math.floor(count)); },
    setCooldownRefill: (count) => { state.cooldown_refill = Math.max(1, Math.floor(count)); },
    setProbeFirstReminder: (on) => { state.probe_first_reminder = on; },
    loadConfig,
    getConfigForApi: () => ({ ...state }),
    validate: () => ({ valid: errors.value.length === 0, errors: [...errors.value] }),
    reset: () => loadConfig(null),
  };
};
