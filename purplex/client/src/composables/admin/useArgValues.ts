/**
 * useArgValues - one call of the author's function as text, a cell per
 * parameter: the first question students see, a known counterexample, or a
 * question the author tries.
 *
 * Cells are literals of the problem's language, read as a student's question
 * is. They are kept by position, so they follow a renamed parameter.
 *
 * A saved call is only sent again once it changed. JSON does not say whether
 * 2 was 2.0, and an integer too large for JavaScript cannot be shown at all.
 */

import { computed, type ComputedRef, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  describeInputErrors,
  formatArgs,
  parseInputValue,
  parseSignatureParams,
} from '../../components/activities/inputs/shared/probeArgs';

/** What the cells are read against. */
export interface ArgValuesOptions {
  /** The problem's canonical signature */
  signature?: () => string;
  /** The problem's language key (null = Python) */
  language?: () => string | null;
}

export interface ArgCellIssue {
  kind: 'missing' | 'error';
  message: string;
}

export interface UseArgValuesReturn {
  /** The text of each parameter, in signature order */
  cells: ComputedRef<string[]>;
  /** What is wrong with each cell; nothing while all of them are empty */
  issues: ComputedRef<(ArgCellIssue | null)[]>;
  isBlank: ComputedRef<boolean>;
  /** Parameter name to value, once every cell has one */
  value: ComputedRef<Record<string, unknown> | null>;
  /** The values in signature order, once every cell has one */
  inOrder: ComputedRef<unknown[] | null>;
  /** Whether a save must send the call: it is not as it was loaded */
  isChanged: ComputedRef<boolean>;
  /** Whether the saved call cannot be shown; it is kept until the author types */
  isUnshown: ComputedRef<boolean>;

  setCell: (index: number, text: string) => void;
  setCells: (texts: readonly string[]) => void;
  /** Follow a parameter added to or removed from the signature */
  insertParameter: (index: number) => void;
  removeParameter: (index: number) => void;
  /** Load a saved call, under the signature and language it was saved with */
  load: (saved: unknown) => void;
}

const isCall = (saved: unknown): saved is Record<string, unknown> =>
  typeof saved === 'object' && saved !== null && !Array.isArray(saved);

const isNothing = (saved: unknown): boolean =>
  !saved || (typeof saved === 'object' && Object.keys(saved).length === 0);

export const useArgValues = (options: ArgValuesOptions = {}): UseArgValuesReturn => {
  const { t } = useI18n();
  const texts = ref<string[]>([]);
  const loaded = ref('');
  const isUnshown = ref(false);

  const signature = computed(() => options.signature?.() ?? '');
  const language = computed(() => options.language?.() ?? null);
  const parameters = computed(() => parseSignatureParams(signature.value));

  const cells = computed(() => parameters.value.map((_, i) => texts.value[i] ?? ''));
  const isBlank = computed(() => cells.value.every(text => text.trim() === ''));

  const parsed = computed(() => parameters.value.map(({ name, type }, i) => {
    if (cells.value[i].trim() === '') {
      const message = t('admin.authoring.issues.missing', { field: name });
      return { value: undefined, issue: { kind: 'missing', message } as ArgCellIssue };
    }
    const { value, error, errorParams } = parseInputValue(cells.value[i], type, language.value);
    const message = describeInputErrors({ [name]: { error, errorParams } }, language.value, t)[name];
    return { value, issue: message ? { kind: 'error', message } as ArgCellIssue : null };
  }));
  const issues = computed(() => parsed.value.map(({ issue }) => isBlank.value ? null : issue));

  const inOrder = computed(() => !isBlank.value && parsed.value.every(({ issue }) => !issue)
    ? parsed.value.map(({ value }) => value)
    : null);
  const value = computed(() => inOrder.value && Object.fromEntries(
    parameters.value.map(({ name }, i) => [name, inOrder.value?.[i]]),
  ));

  /** The cells, and what gives them their meaning. */
  const stateOf = (): string => JSON.stringify(isBlank.value
    ? null
    : [language.value, parameters.value, cells.value]);

  const setCells = (next: readonly string[]): void => {
    texts.value = [...next];
    isUnshown.value = false;
  };

  const load = (saved: unknown): void => {
    const shown = isCall(saved)
      ? formatArgs(saved, parameters.value, language.value)
      : null;
    texts.value = shown ?? [];
    isUnshown.value = shown === null && !isNothing(saved);
    // Emptying one that is not shown is a change too
    loaded.value = isUnshown.value ? '' : stateOf();
  };
  load(null);

  return {
    cells,
    issues,
    isBlank,
    value,
    inOrder,
    isChanged: computed(() => !isUnshown.value && (stateOf() !== loaded.value)),
    isUnshown: computed(() => isUnshown.value),
    setCell: (index, text) => {
      setCells(cells.value.map((old, i) => i === index ? text : old));
    },
    setCells,
    insertParameter: (index) => {
      while (texts.value.length < index) {texts.value.push('');}
      texts.value.splice(index, 0, '');
    },
    removeParameter: (index) => {
      texts.value.splice(index, 1);
    },
    load,
  };
};
