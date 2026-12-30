/**
 * usePromptConfig - what the students of a Prompt problem are shown: an image,
 * terminal runs or a table of calls.
 *
 * What each mode shows is kept while the page is open, also when another mode
 * is chosen. Only the chosen mode's is saved, and only once it changed: JSON
 * does not say whether 2 was 2.0, so an unchanged save must not write it again.
 *
 * The calls are test rows (useTestCases): the arguments are the inputs and the
 * return value is the expected output, with the same fields and the same rules.
 */

import { computed, type ComputedRef, reactive, type Ref, ref } from 'vue';
import type { FunctionCall, TerminalInteraction, TerminalRun } from '@/types';
import type { UseFunctionSignatureReturn } from './useFunctionSignature';
import { useTestCases, type UseTestCasesReturn } from './useTestCases';

// ===== TYPES =====

export type DisplayMode = 'image' | 'terminal' | 'function_table';

export const DISPLAY_MODES: readonly DisplayMode[] = ['function_table', 'terminal', 'image'];

export interface PromptConfig {
  display_mode: DisplayMode;
  display_data: Record<string, unknown>;
  image_url: string;
  image_alt_text: string;
}

/** What is saved; the stored value of a field that is not there stays */
export type PromptConfigApi = Pick<PromptConfig, 'display_mode'> & Partial<PromptConfig>;

export interface PromptConfigOptions {
  /** The parameters and the return type of the calls */
  signature: Pick<UseFunctionSignatureReturn, 'functionParameters' | 'returnType'>;
  /** The problem's language key (null = Python) */
  language: Ref<string | null>;
}

export interface UsePromptConfigReturn {
  displayMode: ComputedRef<DisplayMode>;
  imageUrl: ComputedRef<string>;
  altText: ComputedRef<string>;
  /** Whether the image address can be one; an empty one is only missing */
  isValidUrl: ComputedRef<boolean>;
  runs: ComputedRef<TerminalRun[]>;
  /** The calls as rows of text */
  calls: UseTestCasesReturn;
  /** The calls as students get them */
  functionCalls: ComputedRef<FunctionCall[]>;
  /** Whether the image is not the stored one */
  isImageEdited: ComputedRef<boolean>;
  /** Whether the runs or calls are not the stored ones */
  isDataEdited: ComputedRef<boolean>;

  setDisplayMode: (mode: DisplayMode) => void;
  setImageUrl: (url: string) => void;
  setAltText: (text: string) => void;
  addRun: () => void;
  removeRun: (run: number) => void;
  addLine: (run: number) => void;
  removeLine: (run: number, line: number) => void;
  updateLine: (run: number, line: number, change: Partial<TerminalInteraction>) => void;

  /** Load what is stored, under the signature and language it was saved with */
  loadConfig: (config: Partial<PromptConfig> | null | undefined) => void;
  getConfigForApi: () => PromptConfigApi;
  /** What was sent is now what is stored */
  markSaved: () => void;
  reset: () => void;
}

// ===== COMPOSABLE =====

const newLine = (): TerminalInteraction => ({ type: 'output', text: '' });

export const usePromptConfig = ({ signature, language }: PromptConfigOptions): UsePromptConfigReturn => {
  const state = reactive({
    mode: 'image' as DisplayMode,
    imageUrl: '',
    altText: '',
    runs: [] as TerminalRun[],
    /** Keys of display_data that this editor does not know */
    otherData: {} as Record<string, unknown>,
  });
  const calls = useTestCases({ language });
  /** As last loaded or saved; null for a new problem */
  const stored = ref<{ mode: DisplayMode; imageUrl: string; altText: string; data: string } | null>(null);

  const functionCalls = computed<FunctionCall[]>(() =>
    calls.convertForBackend(signature.functionParameters.value, signature.returnType.value)
      .map(({ inputs, expected_output }) => ({ args: inputs, return_value: expected_output })));

  /** display_data of the chosen mode. */
  const data = computed((): Record<string, unknown> => {
    if (state.mode === 'image') {return {};}
    return {
      schema_version: 1,
      ...state.otherData,
      ...(state.mode === 'terminal' ? { runs: state.runs } : { calls: functionCalls.value }),
    };
  });

  const isModeEdited = computed(() => stored.value?.mode !== state.mode);
  const isImageEdited = computed(() => isModeEdited.value || stored.value?.imageUrl !== state.imageUrl);
  const isDataEdited = computed(() =>
    isModeEdited.value || stored.value?.data !== JSON.stringify(data.value));

  const isValidUrl = computed(() => {
    const text = state.imageUrl.trim();
    if (!text) {return true;}
    try {
      return ['http:', 'https:'].includes(new URL(text).protocol);
    } catch {
      return false;
    }
  });

  const setDisplayMode = (mode: DisplayMode): void => {
    state.mode = mode;
    // A first row to write in
    if (mode === 'terminal' && state.runs.length === 0) {
      addRun();
    } else if (mode === 'function_table' && calls.testCases.value.length === 0) {
      calls.addTestCase(signature.functionParameters.value.length);
    }
  };

  const addRun = (): void => {
    state.runs.push({ interactions: [newLine()] });
  };

  const markStored = (image: { imageUrl: string; altText: string }): void => {
    stored.value = {
      mode: state.mode,
      imageUrl: image.imageUrl,
      altText: image.altText,
      data: JSON.stringify(data.value),
    };
  };

  /** Outside image mode the image was not sent, so what is stored is still that. */
  const markSaved = (): void =>
    markStored(state.mode === 'image' ? state : stored.value ?? { imageUrl: '', altText: '' });

  const reset = (): void => {
    Object.assign(state, { mode: 'image', imageUrl: '', altText: '', runs: [], otherData: {} });
    calls.setTestCases([]);
    stored.value = null;
  };

  const loadConfig = (config: Partial<PromptConfig> | null | undefined): void => {
    reset();
    const { runs, calls: storedCalls, ...otherData } =
      JSON.parse(JSON.stringify(config?.display_data ?? {})) as {
        runs?: TerminalRun[]; calls?: FunctionCall[];
      };
    Object.assign(state, {
      mode: config?.display_mode || 'image',
      imageUrl: config?.image_url ?? '',
      altText: config?.image_alt_text ?? '',
      runs: (runs ?? []).map(run => ({ ...run, interactions: run.interactions ?? [] })),
      otherData,
    });
    calls.loadFromBackend(
      (storedCalls ?? []).map((call, order) => ({
        inputs: call.args ?? [],
        expected_output: call.return_value,
        description: '',
        is_hidden: false,
        is_sample: false,
        order,
      })),
      signature.functionParameters.value,
      signature.returnType.value,
    );
    markStored(state);
  };

  /**
   * The image is only sent while it is on the page: the server would refuse a
   * bad address that the author can no longer see.
   */
  const getConfigForApi = (): PromptConfigApi => ({
    display_mode: state.mode,
    ...(isDataEdited.value ? { display_data: data.value } : {}),
    ...(state.mode === 'image' && isImageEdited.value ? { image_url: state.imageUrl.trim() } : {}),
    ...(state.mode === 'image' && stored.value?.altText !== state.altText
      ? { image_alt_text: state.altText.trim() }
      : {}),
  });

  return {
    displayMode: computed(() => state.mode),
    imageUrl: computed(() => state.imageUrl),
    altText: computed(() => state.altText),
    isValidUrl,
    runs: computed(() => state.runs),
    calls,
    functionCalls,
    isImageEdited,
    isDataEdited,
    setDisplayMode,
    setImageUrl: (url) => { state.imageUrl = url; },
    setAltText: (text) => { state.altText = text; },
    addRun,
    removeRun: (run) => { state.runs.splice(run, 1); },
    addLine: (run) => { state.runs[run].interactions.push(newLine()); },
    removeLine: (run, line) => { state.runs[run].interactions.splice(line, 1); },
    updateLine: (run, line, change) => { Object.assign(state.runs[run].interactions[line], change); },
    loadConfig,
    getConfigForApi,
    markSaved,
    reset,
  };
};
