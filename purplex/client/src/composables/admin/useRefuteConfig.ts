/**
 * useRefuteConfig - the claim of a Refute problem: what students read, the
 * same claim as a check, and a counterexample the author knows.
 */

import { computed, type ComputedRef, reactive } from 'vue';
import { useI18n } from 'vue-i18n';
import { parseSignatureParams } from '../../components/activities/inputs/shared/probeArgs';
import { predicateProblem } from '../../utils/predicateCheck';
import { type ArgValuesOptions, useArgValues, type UseArgValuesReturn } from './useArgValues';

/** What is stored. */
export interface RefuteConfig {
  claim_text: string;
  /** Python expression that is true when the claim holds */
  claim_predicate: string;
  /** Parameter name to value; empty for none */
  expected_counterexample: Record<string, unknown>;
}

/** What is saved; without expected_counterexample, the stored one stays */
export type RefuteConfigApi = Pick<RefuteConfig, 'claim_text' | 'claim_predicate'>
  & Partial<Pick<RefuteConfig, 'expected_counterexample'>>;

export interface UseRefuteConfigReturn {
  claimText: ComputedRef<string>;
  claimPredicate: ComputedRef<string>;
  counterexample: UseArgValuesReturn;
  /** Advice for a claim that does not say it is about every input */
  claimWarning: ComputedRef<string | null>;
  /** What is wrong with the predicate, as far as it can be told while typing */
  predicateError: ComputedRef<string | null>;
  /** Whether the predicate is not the one last loaded or saved */
  isPredicateEdited: ComputedRef<boolean>;
  /** Whether a predicate was there when the problem was last loaded or saved */
  hasStoredPredicate: ComputedRef<boolean>;
  /** The names a predicate can use for the call: the result and the parameters */
  predicateNames: ComputedRef<string[]>;

  setClaimText: (text: string) => void;
  setClaimPredicate: (predicate: string) => void;
  loadConfig: (config: Partial<RefuteConfig> | null | undefined) => void;
  /** Get config for API; the counterexample only once it changed */
  getConfigForApi: () => RefuteConfigApi;
  /** The predicate as sent is now the stored one */
  markSaved: () => void;
  reset: () => void;
}

/** Words of a claim about every input. */
const UNIVERSAL_TERMS =
  /\b(always|never|for all|every|any|all|no|none|guaranteed|must|will|cannot)\b/i;

export const useRefuteConfig = (options: ArgValuesOptions = {}): UseRefuteConfigReturn => {
  const { t } = useI18n();
  const state = reactive({ claimText: '', claimPredicate: '', storedPredicate: '' });
  const counterexample = useArgValues(options);

  const parameterNames = computed(() =>
    parseSignatureParams(options.signature?.() ?? '')
      .map(({ name }) => name.replace(/^\*+/, ''))
      .filter(name => name));

  const loadConfig = (config: Partial<RefuteConfig> | null | undefined): void => {
    state.claimText = config?.claim_text ?? '';
    state.claimPredicate = config?.claim_predicate ?? '';
    state.storedPredicate = state.claimPredicate;
    counterexample.load(config?.expected_counterexample);
  };

  return {
    claimText: computed(() => state.claimText),
    claimPredicate: computed(() => state.claimPredicate),
    counterexample,
    claimWarning: computed(() =>
      state.claimText.trim() && !UNIVERSAL_TERMS.test(state.claimText)
        ? t('admin.authoring.claim.useAbsoluteTerms')
        : null),
    predicateError: computed(() => {
      const problem = predicateProblem(state.claimPredicate, parameterNames.value);
      return problem && t(`admin.authoring.claim.predicateProblems.${problem.key}`, problem.params ?? {});
    }),
    isPredicateEdited: computed(() => state.claimPredicate !== state.storedPredicate),
    hasStoredPredicate: computed(() => state.storedPredicate.trim() !== ''),
    predicateNames: computed(() => ['result', ...parameterNames.value.filter(name => name !== 'result')]),
    setClaimText: (text) => { state.claimText = text; },
    setClaimPredicate: (predicate) => { state.claimPredicate = predicate; },
    loadConfig,
    getConfigForApi: () => ({
      claim_text: state.claimText.trim(),
      claim_predicate: state.claimPredicate.trim(),
      ...(counterexample.isChanged.value
        ? { expected_counterexample: counterexample.value.value ?? {} }
        : {}),
    }),
    markSaved: () => { state.storedPredicate = state.claimPredicate; },
    reset: () => loadConfig(null),
  };
};
