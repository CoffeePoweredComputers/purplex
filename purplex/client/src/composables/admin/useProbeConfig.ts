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
 * default_probe is the question the student's box starts with. The author
 * types its arguments as a student would; they are read against the problem's
 * signature and language, so a change of either is checked at once.
 */

import { computed, type ComputedRef, type DeepReadonly, reactive, readonly, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  describeInputErrors,
  formatArgsLine,
  parseArgsLine,
  parseInputs,
  parseSignatureParams,
} from '@/components/activities/inputs/shared/probeArgs';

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

/** What the default question is read against. */
export interface ProbeConfigOptions {
  /** The problem's canonical signature */
  signature?: () => string;
  /** The problem's language key (null = Python) */
  language?: () => string | null;
}

/** Settings as a problem in the database may still hold them. */
export type StoredProbeConfig = Partial<Omit<ProbeConfig, 'probe_mode'>> & {
  probe_mode?: string;
};

export interface UseProbeConfigReturn {
  /** Readonly probe config */
  config: DeepReadonly<ProbeRules>;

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
  /** Arguments of the default question, as typed */
  defaultProbeText: ComputedRef<string>;
  /** Whether a saved default question cannot be shown as text; kept until the author types */
  keepsSavedDefault: ComputedRef<boolean>;
  /** Why the default question cannot be asked, or null */
  defaultProbeError: ComputedRef<string | null>;
  /** Function name of the signature, to show around the arguments */
  functionName: ComputedRef<string>;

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
  /** Set the default question's arguments ('' for none) */
  setDefaultProbeText: (text: string) => void;

  /** Load config from problem data */
  loadConfig: (config: StoredProbeConfig | null | undefined) => void;
  /** Get config for API; without default_probe, the saved one is kept */
  getConfigForApi: () => ProbeRules & Partial<Pick<ProbeConfig, 'default_probe'>>;
  /** Validate the configuration */
  validate: () => { valid: boolean; errors: string[] };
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

export const useProbeConfig = (options: ProbeConfigOptions = {}): UseProbeConfigReturn => {
  const { t } = useI18n();
  const state = reactive<ProbeRules>({ ...DEFAULTS });
  const defaultProbeText = ref('');
  const keepsSavedDefault = ref(false);

  // ===== Computed =====

  const signature = computed(() => options.signature?.() ?? '');
  const language = computed(() => options.language?.() ?? null);
  const parameters = computed(() => parseSignatureParams(signature.value));
  const functionName = computed(() => signature.value.match(/([^\s(]+)\s*\(/)?.[1] ?? 'f');

  const defaultProbe = computed((): { value: Record<string, unknown> | null; error: string | null } => {
    if (defaultProbeText.value.trim() === '') {
      return { value: null, error: null };
    }
    const names = parameters.value.map(p => p.name);
    const { raw, lineError } = parseArgsLine(defaultProbeText.value, names);
    if (lineError) {
      const name = lineError.code === 'tooManyPositional' ? functionName.value : lineError.name;
      return { value: null, error: t(`problems.probe.lineError.${lineError.code}`, { name }) };
    }
    const missing = names.filter(name => raw[name] === '');
    if (missing.length > 0) {
      const error = t('admin.editors.probeSettings.validation.defaultProbeMissing', { names: missing.join(', ') });
      return { value: null, error };
    }
    const { values, errors: found } = parseInputs(parameters.value, raw, language.value);
    const [first] = Object.entries(describeInputErrors(found, language.value, t));
    return first
      ? { value: null, error: `${first[0]}: ${first[1]}` }
      : { value: values, error: null };
  });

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
    if (defaultProbe.value.error) {
      found.push(defaultProbe.value.error);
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
    const saved = config?.default_probe;
    defaultProbeText.value = saved ? formatArgsLine(saved, parameters.value, language.value) : '';
    keepsSavedDefault.value = !!saved && defaultProbeText.value === '';
  };

  return {
    config: readonly(state),
    probeMode: computed(() => state.probe_mode),
    maxProbes: computed(() => state.max_probes),
    refillSeconds: computed(() => state.refill_seconds),
    cooldownAttempts: computed(() => state.cooldown_attempts),
    cooldownRefill: computed(() => state.cooldown_refill),
    probeFirstReminder: computed(() => state.probe_first_reminder),
    defaultProbeText: computed(() => defaultProbeText.value),
    keepsSavedDefault: computed(() => keepsSavedDefault.value),
    defaultProbeError: computed(() => defaultProbe.value.error),
    functionName,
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
    setDefaultProbeText: (text) => {
      defaultProbeText.value = text;
      keepsSavedDefault.value = false;
    },
    loadConfig,
    getConfigForApi: () => (keepsSavedDefault.value
      ? { ...state }
      : { ...state, default_probe: defaultProbe.value.value }),
    validate: () => ({ valid: errors.value.length === 0, errors: [...errors.value] }),
    reset: () => loadConfig(null),
  };
};
