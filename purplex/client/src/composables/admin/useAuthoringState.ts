/**
 * useAuthoringState - the state of one authoring panel beside the problem
 * itself: which tab is open, how far each step is, what blocks a save, which
 * steps may be out of date, and the pinned pane.
 *
 * Everything here is in memory. The problem's data stays in useProblemEditor.
 */

import { computed, type ComputedRef, nextTick, type Ref, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import type { AuthoringDeclaration, SectionName } from '../../components/admin/authoring/types';
import { headerMatches } from '../../utils/signatureForm';
import {
  type AuthoringIssue,
  collectIssues,
  isStarted,
  probeConfigOf,
  READY_TEXT,
  type StepName,
  stepsOf,
  VERDICTS,
} from './authoringRules';
import { useArgValues, type UseArgValuesReturn } from './useArgValues';
import { usePaneLayout, type UsePaneLayoutReturn } from './usePaneLayout';
import type { UseProblemEditorReturn } from './useProblemEditor';
import { useReferenceRunner, type UseReferenceRunnerReturn } from './useReferenceRunner';

/** Nothing yet, something missing, complete, maybe out of date, or wrong. */
export type StepState = 'empty' | 'todo' | 'ok' | 'stale' | 'error';

export interface AuthoringStep {
  name: StepName;
  /** Its place in the tab bar, from 1 */
  number: number;
  needs: string[];
  state: StepState;
  /** The state in words */
  status: string;
}

export interface UseAuthoringStateReturn {
  steps: ComputedRef<AuthoringStep[]>;
  activeTab: Ref<SectionName>;
  /** The step of the open tab */
  activeStep: ComputedRef<AuthoringStep | undefined>;
  issues: ComputedRef<AuthoringIssue[]>;
  /** What stops a save, in step order */
  blockingIssues: ComputedRef<AuthoringIssue[]>;
  /** What is wrong with the control with this DOM id, if anything */
  issueAt: (focusId: string) => AuthoringIssue | undefined;

  /** How far a pane part or a tab is, by its declared name */
  stateOfNeed: (need: string) => StepState;
  /** The parts that changed after the open tab was filled in */
  staleNeeds: ComputedRef<string[]>;
  /** The author looked at the open tab again and it still holds */
  confirmStillRight: () => void;

  /** Open a tab, or the pane and put the focus in it */
  openStep: (name: StepName) => void;
  openNeed: (need: string) => void;
  /** Show the control with the problem and put the focus in it */
  goToIssue: (issue: AuthoringIssue) => Promise<void>;

  pane: UsePaneLayoutReturn;
  /** Whether the signature form is open in the pane */
  signatureOpen: Ref<boolean>;
  openSignature: () => void;
  closeSignature: () => void;
  /** Whether the reference's first line fits the signature; null without one */
  firstLineMatches: ComputedRef<boolean | null>;
  /** 1-based lines of the reference that the focused row is about */
  litLines: Ref<number[]>;
  lightLines: (lines: number[]) => void;
  runner: UseReferenceRunnerReturn;
  /** The question the author tries under the function; it is never saved */
  question: UseArgValuesReturn;
  /** Every value written per parameter follows the signature */
  insertParameter: (index: number) => void;
  removeParameter: (index: number) => void;
}

/** The pane part a declared need names is a step of its own in the tab bar. */
const PANE_FIELDS: Record<string, string> = {
  signature: 'function_signature',
  reference: 'reference_solution',
};

export const useAuthoringState = (
  editor: UseProblemEditorReturn,
  declaration: ComputedRef<AuthoringDeclaration>,
): UseAuthoringStateReturn => {
  const { t } = useI18n();
  const pane = usePaneLayout();
  const question = useArgValues({
    signature: () => editor.form.form.function_signature,
    language: () => editor.programmingLanguage.value,
  });
  const runner = useReferenceRunner(editor, question);
  const activeTab = ref<SectionName>('basics');
  const signatureOpen = ref(false);
  const litLines = ref<number[]>([]);

  const declared = computed(() => stepsOf(declaration.value));
  const issues = computed(() => collectIssues(declaration.value, editor, t));
  const blockingIssues = computed(() => issues.value.filter(issue => issue.blocking));

  const firstLineMatches = computed(() => headerMatches(
    editor.form.form.reference_solution,
    editor.form.form.function_signature,
    editor.languageKey.value,
  ));

  // ===== OUT OF DATE =====

  /** The content of a pane part or a tab, to tell whether it changed. */
  const contentOf = (name: string): string => {
    const { form } = editor.form;
    switch (name) {
      case 'signature':
        // A Python function is called by the name in its code, so another name
        // in the signature changes nothing that builds on it
        return JSON.stringify([
          editor.languageKey.value,
          editor.signature.functionParameters.value.map(({ name: param, type }) => [param, type]),
          editor.signature.returnType.value,
          editor.isDefaultLanguage.value ? null : editor.extractFunctionName(),
        ]);
      case 'reference':
        return form.reference_solution;
      case 'tests':
        // The values, not how they are typed: a save writes [1, 2] as [1,2]
        return JSON.stringify(editor.testCases.convertForBackend(
          editor.signature.functionParameters.value, editor.signature.returnType.value,
        ).map(({ inputs, expected_output }) => [inputs, expected_output]));
      case 'hints':
        return JSON.stringify(editor.hints.getHintsArray());
      case 'levels':
        return JSON.stringify(editor.segmentation.config);
      case 'bug':
        return JSON.stringify(editor.debugFixConfig.config);
      case 'probes': {
        const { config, defaultQuestion } = probeConfigOf(editor);
        return JSON.stringify([config, defaultQuestion.cells.value]);
      }
      case 'claim': {
        const { claimText, claimPredicate, counterexample } = editor.refuteConfig;
        return JSON.stringify([claimText.value, claimPredicate.value, counterexample.cells.value]);
      }
      case 'stimulus': {
        const { displayMode, imageUrl, altText, runs, calls } = editor.promptConfig;
        return JSON.stringify([
          displayMode.value, imageUrl.value, altText.value, runs.value,
          calls.testCases.value.map(row => [row.inputs, row.expected_output]),
        ]);
      }
      default:
        return '';
    }
  };

  // Per tab: what it builds on, as it was when the tab was last filled in
  const builtOn = ref<Record<string, Record<string, string>>>({});

  const settle = (name: string, needs: string[]): void => {
    builtOn.value[name] = Object.fromEntries(needs.map(need => [need, contentOf(need)]));
  };

  const changedNeeds = ({ name, needs }: { name: StepName; needs: string[] }): string[] =>
    isStarted(name, editor)
      ? needs.filter(need => builtOn.value[name]?.[need] !== contentOf(need))
      : [];

  // ===== STEPS =====

  const partState = (field: string): StepState => {
    const own = issues.value.filter(issue => issue.field === field);
    if (own.some(issue => issue.kind === 'error')) {return 'error';}
    return own.length > 0 ? 'todo' : 'ok';
  };

  const steps = computed<AuthoringStep[]>(() => declared.value.map((step, index) => {
    const own = issues.value.filter(issue => issue.step === step.name);
    const errors = own.filter(issue => issue.kind === 'error').length;
    const missing = own.length - errors;
    const changed = changedNeeds(step);
    const verdict = VERDICTS[step.name]?.(editor, runner, t);

    let state: StepState = 'ok';
    let status = READY_TEXT[step.name]?.(editor, runner, t) ?? t('admin.authoring.status.ready');
    if (errors > 0) {
      state = 'error';
      status = t('admin.authoring.status.problems', { count: errors }, errors);
    } else if (missing > 0) {
      const started = isStarted(step.name, editor);
      state = started ? 'todo' : 'empty';
      status = started
        ? t('admin.authoring.status.missing', { count: missing }, missing)
        : t('admin.authoring.status.notStarted');
    } else if (verdict && !(verdict.state === 'todo' && changed.length > 0)) {
      // What is only unfinished may stay so: it does not hide a change
      ({ state, status } = verdict);
    } else if (changed.length > 0) {
      state = 'stale';
      status = t('admin.authoring.status.check', { part: t(`admin.authoring.sections.${changed[0]}`) });
    } else if (step.name === 'function' && firstLineMatches.value === false) {
      state = 'stale';
      status = t('admin.authoring.status.differsFromSignature');
    }
    return { name: step.name, number: index + 1, needs: step.needs, state, status };
  }));

  const activeStep = computed(() => steps.value.find(step => step.name === activeTab.value));

  const staleNeeds = computed(() => activeStep.value ? changedNeeds(activeStep.value) : []);

  const stateOfNeed = (need: string): StepState =>
    need in PANE_FIELDS
      ? partState(PANE_FIELDS[need])
      : steps.value.find(step => step.name === need)?.state ?? 'ok';

  const confirmStillRight = (): void => {
    if (activeStep.value) {
      settle(activeStep.value.name, activeStep.value.needs);
    }
  };

  // Another type, or the first: open it as it is declared
  watch(declaration, (next) => {
    pane.apply(next.pane);
    activeTab.value = next.tabs[0].section;
    litLines.value = [];
    signatureOpen.value = !editor.isEditing.value;
    question.load(null);
    declared.value.forEach(step => settle(step.name, step.needs));
  }, { immediate: true });

  // An edit of a tab settles it: the author wrote it with what is there now.
  // When what it builds on changed at the same time, the tab followed that
  // change (a parameter was added or removed), and the author has not looked.
  watch(
    () => declared.value.map(step => ({
      ...step, own: contentOf(step.name), built: JSON.stringify(step.needs.map(contentOf)),
    })),
    (now, before) => {
      now.forEach((step) => {
        const was = before.find(({ name }) => name === step.name);
        if (was && was.own !== step.own && was.built === step.built) {
          settle(step.name, step.needs);
        }
      });
    },
  );

  // ===== THE SIGNATURE =====

  const calls = [
    editor.probeableCodeConfig.defaultQuestion,
    editor.probeableSpecConfig.defaultQuestion,
    editor.refuteConfig.counterexample,
    question,
  ];

  const insertParameter = (index: number): void => {
    [editor.testCases, editor.promptConfig.calls].forEach(table => table.insertInput(index));
    calls.forEach(call => call.insertParameter(index));
  };

  const removeParameter = (index: number): void => {
    [editor.testCases, editor.promptConfig.calls].forEach(table => table.removeInput(index));
    calls.forEach(call => call.removeParameter(index));
  };

  // ===== GOING THERE =====

  const focus = async (id: string): Promise<void> => {
    await nextTick();
    const target = document.getElementById(id);
    // A code editor takes its input in a hidden textarea
    const control = target?.querySelector<HTMLElement>('.ace_text-input') ?? target;
    control?.scrollIntoView?.({ block: 'nearest' });
    control?.focus();
  };

  const openPane = async (id: string): Promise<void> => {
    pane.show();
    if (id.startsWith('signature_')) {
      signatureOpen.value = true;
    }
    await focus(id);
    // Last: the control that led here may be gone, which counts as leaving
    pane.enter();
  };

  const openStep = (name: StepName): void => {
    if (name === 'function') {
      const isUnsigned = !editor.form.form.function_signature.trim();
      void openPane(isUnsigned ? 'signature_name' : 'reference_solution');
      return;
    }
    pane.leave();
    if (activeTab.value !== name) {
      activeTab.value = name;
      litLines.value = [];
    }
  };

  const openNeed = (need: string): void => {
    if (need in PANE_FIELDS) {
      void openPane(need === 'signature' ? 'signature_name' : 'reference_solution');
    } else {
      openStep(need as SectionName);
    }
  };

  const goToIssue = (issue: AuthoringIssue): Promise<void> => {
    if (issue.step === 'function') {
      return openPane(issue.focusId);
    }
    openStep(issue.step);
    if (issue.hintTab) {
      editor.hints.openTab(issue.hintTab);
    }
    return focus(issue.focusId);
  };

  return {
    steps,
    activeTab,
    activeStep,
    issues,
    blockingIssues,
    issueAt: focusId => issues.value.find(issue => issue.focusId === focusId),
    stateOfNeed,
    staleNeeds,
    confirmStillRight,
    openStep,
    openNeed,
    goToIssue,
    pane,
    signatureOpen,
    openSignature: () => {
      signatureOpen.value = true;
    },
    closeSignature: () => {
      signatureOpen.value = false;
    },
    firstLineMatches,
    litLines,
    lightLines: (lines) => {
      litLines.value = lines;
    },
    runner,
    question,
    insertParameter,
    removeParameter,
  };
};
