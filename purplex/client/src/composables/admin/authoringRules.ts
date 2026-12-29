/**
 * What an authoring panel still needs before a save, and how far each of its
 * tabs is. Pure functions over the editor's state: only the open tab is
 * mounted, so no section reports its own problems.
 *
 * The declaration says which fields are required. What depends on the other
 * values (a test cell, a type's own rules) is here. A rule that the previous
 * editors did not have applies only to a new problem or a value the author
 * edited, so an existing problem always saves as it is.
 */

import type { AuthoringDeclaration, SectionName } from '../../components/admin/authoring/types';
import type { TestCaseDisplay } from '../../types';
import { log } from '../../utils/logger';
import { chosenType, isStub, parseDefSignature, validateSignatureForm } from '../../utils/signatureForm';
import { parseSignatureText } from '../../utils/signatureText';
import { getLanguageInfo, supportsSuggestedTrace } from '../useProgrammingLanguages';
import type { UseArgValuesReturn } from './useArgValues';
import type { HintTabType } from './useHintsConfig';
import { MIN_OPTIONS } from './useMcqOptions';
import type { UseProbeConfigReturn } from './useProbeConfig';
import type { UseProblemEditorReturn } from './useProblemEditor';
import type { UseReferenceRunnerReturn } from './useReferenceRunner';
import type { UseTestCasesReturn } from './useTestCases';

type Translate = (key: string, params?: Record<string, unknown>, plural?: number) => string;

/** A tab, or the pinned pane of a type with a function. */
export type StepName = SectionName | 'function';

export interface AuthoringIssue {
  /** Serializer field it is about */
  field: string;
  step: StepName;
  kind: 'missing' | 'error';
  /** Whether it stops a save */
  blocking: boolean;
  /** What to fill in or correct, for the list beside Save */
  label: string;
  /** What is wrong, next to the field */
  message: string;
  /** DOM id of the control that corrects it */
  focusId: string;
  /** Which hint must be open to show it */
  hintTab?: HintTabType;
}

type StepIssue = Omit<AuthoringIssue, 'step'>;

interface RuleContext {
  editor: UseProblemEditorReturn;
  t: Translate;
}

// ===== FIELDS =====

const isBlank = (value: unknown): boolean => !String(value ?? '').trim();

/** Whether nothing was written in a row of values yet. */
export const isBlankRow = (row: TestCaseDisplay): boolean =>
  isBlank(row.expected_output) && (row.inputs ?? []).every(isBlank);

/** For each field a type may require: whether it is empty. */
const EMPTY: Record<string, (editor: UseProblemEditorReturn) => boolean> = {
  title: editor => isBlank(editor.form.form.title),
  description: editor => isBlank(editor.form.form.description),
  function_signature: editor => isBlank(editor.form.form.function_signature),
  reference_solution: editor => isBlank(editor.form.form.reference_solution),
  test_cases: editor => editor.testCases.testCases.value.length === 0,
  buggy_code: editor => !editor.debugFixConfig.hasBuggyCode.value,
  claim_text: editor => isBlank(editor.refuteConfig.claimText.value),
  claim_predicate: editor => isBlank(editor.refuteConfig.claimPredicate.value),
  // A new problem starts with one
  display_mode: () => false,
  question_text: editor => isBlank(editor.mcqOptions.questionText.value),
  options: editor => editor.mcqOptions.options.value.length < MIN_OPTIONS,
};

/** The question settings of the problem's type. */
export const probeConfigOf = (editor: UseProblemEditorReturn): UseProbeConfigReturn =>
  editor.form.form.problem_type === 'probeable_code'
    ? editor.probeableCodeConfig
    : editor.probeableSpecConfig;

/** The control of a field, where its name is not the control's id. */
const FOCUS_IDS: Record<string, string> = {
  function_name: 'reference_solution',
  function_signature: 'signature_name',
  test_cases: 'tests_add',
  tags: 'tags',
  segmentation_config: 'levels_enabled',
  segmentation_threshold: 'levels_threshold',
  requires_highlevel_comprehension: 'levels_enabled',
  bug_hints: 'bug_hint_add',
  default_probe: 'default_probe_0',
  expected_counterexample: 'counterexample_0',
  display_data: 'display_mode',
  options: 'option_add',
};

const focusIdOf = (field: string): string => FOCUS_IDS[field] ?? field;

const fieldLabel = (field: string, t: Translate): string => t(`admin.authoring.fields.${field}`);

function missing(field: string, t: Translate): StepIssue {
  const label = fieldLabel(field, t);
  return {
    field,
    kind: 'missing',
    blocking: true,
    label,
    message: t('admin.authoring.issues.missing', { field: label }),
    focusId: focusIdOf(field),
  };
}

// ===== RULES PER STEP =====

const MISSING_SIGNATURE_KEYS = new Set([
  'nameRequired', 'paramNameRequired', 'typeRequired', 'returnRequired',
]);

/**
 * Problems of the signature form, for a signature the author wrote in it. A
 * stored Python signature is left alone; one in Java or C always had to fit.
 */
function signatureIssues({ editor, t }: RuleContext): StepIssue[] {
  const text = editor.form.form.function_signature;
  const checked = editor.isSignatureEdited.value || !editor.isDefaultLanguage.value;
  const parsed = parseSignatureText(text);
  if (isBlank(text) || !checked || !parsed) {
    return [];
  }
  const language = editor.languageKey.value;
  const info = getLanguageInfo(language);
  const form = {
    ...parseDefSignature(text),
    params: parsed.params.map(({ name, annotation }) => ({ name, type: chosenType(annotation, language) })),
    returnType: chosenType(parsed.returns, language),
  };
  return validateSignatureForm(form, language, info?.signature_types ?? [])
    .map(({ target, key, params }) => ({
      field: 'function_signature',
      kind: MISSING_SIGNATURE_KEYS.has(key) ? 'missing' : 'error',
      blocking: true,
      label: fieldLabel('function_signature', t),
      message: t(`admin.editors.signatureForm.errors.${key}`, {
        ...params, language: info?.label ?? language,
      }),
      focusId: typeof target === 'string'
        ? `signature_${target}`
        : `signature_param_${target.param}`,
    }));
}

function functionIssues(context: RuleContext): StepIssue[] {
  const { editor, t } = context;
  const { function_signature: signature, reference_solution: code } = editor.form.form;
  const found = signatureIssues(context);
  if (isStub(code, signature, editor.languageKey.value)) {
    found.push({
      ...missing('reference_solution', t), blocking: editor.isReferenceEdited.value,
    });
  }
  return found;
}

interface CallRows {
  table: UseTestCasesReturn;
  field: string;
  /** The cells have the ids `<prefix>_<row>_input_<i>` and `<prefix>_<row>_expected` */
  idPrefix: string;
  /** What a row is called, by its number */
  rowLabel: string;
  /** What the value after the inputs is called */
  outputLabel: string;
}

/** Problems of rows with a value per parameter and one the function returns. */
function rowIssues(
  { editor, t }: RuleContext, { table, field, idPrefix, rowLabel, outputLabel }: CallRows,
): StepIssue[] {
  const parameters = editor.signature.functionParameters.value;
  const returnType = editor.signature.returnType.value;

  return table.testCases.value.flatMap((row, index) => {
    const label = t(rowLabel, { number: index + 1 });
    const issue = (
      kind: StepIssue['kind'], blocking: boolean, message: string, focusId: string,
    ): StepIssue => ({ field, kind, blocking, label, message, focusId });
    const found: StepIssue[] = [];

    parameters.forEach((parameter, i) => {
      const focusId = `${idPrefix}_${index}_input_${i}`;
      // A stored row may be shorter than the signature: nothing was typed there
      const isShown = !row.stored || i < (row.inputs?.length ?? 0);
      const message = table.getParameterValidationError(row, i, parameters);
      if (message) {
        found.push(issue('error', !table.isStoredInput(row, i, parameter.type), message, focusId));
      } else if (isShown && isBlank(row.inputs?.[i])) {
        found.push(issue(
          'missing', true,
          t('admin.authoring.issues.missing', { field: parameter.name }), focusId,
        ));
      }
    });

    const focusId = `${idPrefix}_${index}_expected`;
    const message = table.getOutputValidationError(row, returnType);
    if (message) {
      found.push(issue('error', !table.isStoredOutput(row, returnType), message, focusId));
    } else if (isBlank(row.expected_output)) {
      found.push(issue(
        'missing', true,
        t('admin.authoring.issues.missing', { field: t(outputLabel) }), focusId,
      ));
    }

    for (const text of table.getServerErrors(index)) {
      found.push(issue('error', false, text, `${idPrefix}_${index}_input_0`));
    }
    return found;
  });
}

const testIssues = (context: RuleContext): StepIssue[] => rowIssues(context, {
  table: context.editor.testCases,
  field: 'test_cases',
  idPrefix: 'test',
  rowLabel: 'admin.authoring.tests.testNumber',
  outputLabel: 'admin.authoring.tests.expected',
});

const referenceLineCount = (editor: UseProblemEditorReturn): number =>
  editor.form.form.reference_solution.trimEnd().split('\n').length;

function hintIssues({ editor, t }: RuleContext): StepIssue[] {
  const { hints } = editor.hints;
  const blocking = editor.areHintsEdited.value;
  const lineCount = referenceLineCount(editor);
  const issue = (hintTab: HintTabType, message: string, focusId: string): StepIssue => ({
    field: hintTab,
    kind: 'error',
    blocking,
    label: t(`admin.authoring.hints.types.${hintTab}`),
    message,
    focusId,
    hintTab,
  });

  const found: StepIssue[] = [];
  hints.variable_fade.content.mappings.forEach(({ from, to }, i) => {
    if (isBlank(from) || isBlank(to)) {
      found.push(issue(
        'variable_fade',
        t('admin.authoring.hints.mappingIncomplete', { number: i + 1 }),
        `hint_mapping_${i}_${isBlank(from) ? 'from' : 'to'}`,
      ));
    }
  });
  hints.subgoal_highlight.content.subgoals.forEach((subgoal, i) => {
    const { line_start: start, line_end: end } = subgoal;
    const inOrder = Number.isInteger(start) && Number.isInteger(end) && start >= 1 && start <= end;
    if (!inOrder || end > lineCount) {
      found.push(issue(
        'subgoal_highlight',
        t('admin.authoring.hints.subgoalLines', { number: i + 1, count: lineCount }),
        `hint_subgoal_${i}_start`,
      ));
    } else if (isBlank(subgoal.title)) {
      found.push(issue(
        'subgoal_highlight',
        t('admin.authoring.hints.subgoalTitleMissing', { number: i + 1 }),
        `hint_subgoal_${i}_title`,
      ));
    }
  });
  const trace = hints.suggested_trace;
  const offered = trace.is_enabled && supportsSuggestedTrace(editor.programmingLanguage.value);
  if (offered && isBlank(trace.content.suggested_call)) {
    found.push(issue('suggested_trace', t('admin.authoring.hints.callMissing'), 'hint_call'));
  }
  return found;
}

function levelIssues({ editor, t }: RuleContext): StepIssue[] {
  const { config, invalidCodeLines, isEdited, isEnabled } = editor.segmentation;
  if (!isEnabled.value) {
    return [];
  }
  const lineCount = referenceLineCount(editor);
  const issue = (
    kind: StepIssue['kind'], blocking: boolean, message: string, focusId: string,
  ): StepIssue => ({
    field: 'segmentation_config', kind, blocking, label: fieldLabel('segmentation_config', t), message, focusId,
  });

  return (['relational', 'multi_structural'] as const).flatMap(example =>
    config.examples[example].segments.flatMap((text, index) => {
      const found: StepIssue[] = [];
      const lines = config.examples[example].code_lines[index] ?? [];
      const invalid = invalidCodeLines.value.find(row => row.example === example && row.index === index);
      // A row without a text is not saved, so its lines would be lost
      if (isBlank(text) && (lines.length > 0 || invalid)) {
        found.push(issue(
          'missing', isEdited.value,
          t('admin.authoring.levels.textMissing', { number: index + 1 }), `levels_${example}_${index}_text`,
        ));
      }
      const linesId = `levels_${example}_${index}_lines`;
      if (invalid) {
        found.push(issue('error', true, t('admin.authoring.levels.notLines', { text: invalid.text }), linesId));
      } else if (lines.some(line => line < 1 || line > lineCount)) {
        found.push(issue(
          'error', isEdited.value,
          t('admin.authoring.levels.outsideReference', { count: lineCount }), linesId,
        ));
      }
      return found;
    }));
}

function bugIssues({ editor, t }: RuleContext): StepIssue[] {
  const { debugFixConfig: config, form } = editor;
  const found: StepIssue[] = [];
  if (config.hasBuggyCode.value && !config.codesDiffer(form.form.reference_solution)) {
    found.push({
      field: 'buggy_code',
      kind: 'error',
      blocking: true,
      label: fieldLabel('buggy_code', t),
      message: t('admin.authoring.bug.sameAsReference'),
      focusId: 'buggy_code',
    });
  }
  config.bugHints.value.forEach((hint, i) => {
    if (isBlank(hint.text)) {
      const label = t('admin.authoring.bug.hintText', { number: i + 1 });
      found.push({
        field: 'bug_hints',
        kind: 'missing',
        blocking: config.hintsEdited.value,
        label,
        message: t('admin.authoring.issues.missing', { field: label }),
        focusId: `bug_hint_${i}`,
      });
    }
  });
  return found;
}

/** Problems of a call the author writes a value per parameter for. */
function callIssues(field: string, call: UseArgValuesReturn, idPrefix: string, t: Translate): StepIssue[] {
  return call.issues.value.flatMap((found, index) => found ? [{
    field,
    ...found,
    blocking: true,
    label: fieldLabel(field, t),
    focusId: `${idPrefix}_${index}`,
  }] : []);
}

function probeIssues({ editor, t }: RuleContext): StepIssue[] {
  const { limits, defaultQuestion } = probeConfigOf(editor);
  return [
    ...limits.value.flatMap(({ field, error }) => error ? [{
      field,
      kind: 'error' as const,
      blocking: true,
      label: fieldLabel(field, t),
      message: error,
      focusId: field,
    }] : []),
    ...callIssues('default_probe', defaultQuestion, 'default_probe', t),
  ];
}

function claimIssues({ editor, t }: RuleContext): StepIssue[] {
  const { counterexample, isPredicateEdited, predicateError } = editor.refuteConfig;
  const found = callIssues('expected_counterexample', counterexample, 'counterexample', t);
  if (predicateError.value) {
    found.unshift({
      field: 'claim_predicate',
      kind: 'error',
      // The server reads a stored one again when what it is about changed
      blocking: isPredicateEdited.value || editor.isSignatureEdited.value ||
        !editor.isDefaultLanguage.value,
      label: fieldLabel('claim_predicate', t),
      message: predicateError.value,
      focusId: 'claim_predicate',
    });
  }
  return found;
}

/**
 * Stored calls with more values than the signature has parameters: those have
 * no cell, yet students see them. After a `*args` there may be any number.
 */
function extraValueIssues({ editor, t }: RuleContext): StepIssue[] {
  const parameters = editor.signature.functionParameters.value;
  if (parameters.some(({ name }) => name.startsWith('*'))) {
    return [];
  }
  return editor.promptConfig.calls.testCases.value.flatMap(({ inputs = [] }, index) =>
    inputs.length > parameters.length ? [{
      field: 'display_data',
      kind: 'error' as const,
      blocking: false,
      label: t('admin.authoring.stimulus.call', { number: index + 1 }),
      message: t('admin.authoring.stimulus.extraValues', {
        values: inputs.slice(parameters.length).join(', '),
      }),
      focusId: `call_${index}_remove`,
    }] : []);
}

/** The chosen mode decides what students must be shown. */
function stimulusIssues(context: RuleContext): StepIssue[] {
  const { editor, t } = context;
  const config = editor.promptConfig;
  const needed = (label: string, message: string, focusId: string): StepIssue => ({
    field: 'display_data', kind: 'missing', blocking: config.isDataEdited.value, label, message, focusId,
  });

  if (config.displayMode.value === 'image') {
    if (isBlank(config.imageUrl.value)) {
      return [{ ...missing('image_url', t), blocking: config.isImageEdited.value }];
    }
    return config.isValidUrl.value ? [] : [{
      ...missing('image_url', t),
      kind: 'error',
      blocking: config.isImageEdited.value,
      message: t('admin.authoring.stimulus.notAnAddress'),
    }];
  }

  if (config.displayMode.value === 'terminal') {
    if (config.runs.value.length === 0) {
      return [needed(
        t('admin.authoring.stimulus.run', { number: 1 }), t('admin.authoring.stimulus.noRuns'), 'run_add',
      )];
    }
    return config.runs.value.flatMap(({ interactions }, r) => {
      const label = t('admin.authoring.stimulus.run', { number: r + 1 });
      if (interactions.length === 0) {
        return [needed(label, t('admin.authoring.stimulus.noLines', { number: r + 1 }), `run_${r}_add`)];
      }
      return interactions.flatMap(({ text }, l) => isBlank(text)
        ? [needed(
          label,
          t('admin.authoring.stimulus.lineEmpty', { run: r + 1, line: l + 1 }),
          `run_${r}_line_${l}`,
        )]
        : []);
    });
  }

  if (config.calls.testCases.value.length === 0) {
    return [needed(
      t('admin.authoring.stimulus.call', { number: 1 }), t('admin.authoring.stimulus.noCalls'), 'call_add',
    )];
  }
  return [
    ...rowIssues(context, {
      table: config.calls,
      field: 'display_data',
      idPrefix: 'call',
      rowLabel: 'admin.authoring.stimulus.call',
      outputLabel: 'admin.authoring.stimulus.returns',
    }),
    ...extraValueIssues(context),
  ];
}

/** The letter students see before an option. */
export const optionLetter = (index: number): string => String.fromCharCode(65 + index);

function questionIssues({ editor, t }: RuleContext): StepIssue[] {
  const { options, correctOptions, allowMultiple, areOptionsEdited } = editor.mcqOptions;
  const issue = (
    kind: StepIssue['kind'], label: string, message: string, focusId: string,
  ): StepIssue => ({ field: 'options', kind, blocking: areOptionsEdited.value, label, message, focusId });

  const found = options.value.flatMap(({ text }, index) => {
    const label = t('admin.authoring.mcq.option', { letter: optionLetter(index) });
    return isBlank(text)
      ? [issue('missing', label, t('admin.authoring.issues.missing', { field: label }), `option_${index}_text`)]
      : [];
  });
  const correct = t('admin.authoring.mcq.correctAnswer');
  if (correctOptions.value.length === 0) {
    found.push(issue('missing', correct, t('admin.authoring.mcq.markCorrect'), 'option_0_correct'));
  } else if (correctOptions.value.length > 1 && !allowMultiple.value) {
    found.push(issue('error', correct, t('admin.authoring.mcq.severalCorrect'), 'allow_multiple'));
  }
  return found;
}

const STEP_RULES: Partial<Record<StepName, (context: RuleContext) => StepIssue[]>> = {
  function: functionIssues,
  tests: testIssues,
  hints: hintIssues,
  levels: levelIssues,
  bug: bugIssues,
  probes: probeIssues,
  claim: claimIssues,
  stimulus: stimulusIssues,
  question: questionIssues,
};

// ===== STEPS =====

export interface DeclaredStepInfo {
  name: StepName;
  /** Pane parts and tabs it builds on, by their declared names */
  needs: string[];
  fields: string[];
  required: string[];
}

/** The steps of a panel in the order an author fills them in: the pane after the first tab. */
export function stepsOf(declaration: AuthoringDeclaration): DeclaredStepInfo[] {
  const steps: DeclaredStepInfo[] = declaration.tabs.map(tab => ({
    name: tab.section, needs: tab.needs, fields: tab.fields, required: tab.required,
  }));
  if (declaration.pane.slot === 'function') {
    const { parts } = declaration.pane;
    steps.splice(1, 0, {
      name: 'function',
      needs: [],
      fields: parts.flatMap(part => part.fields),
      required: parts.flatMap(part => part.required),
    });
  }
  return steps;
}

/** Everything the panel's steps still need, in their order. */
export function collectIssues(
  declaration: AuthoringDeclaration,
  editor: UseProblemEditorReturn,
  t: Translate,
): AuthoringIssue[] {
  const server = editor.serverErrors.value;
  return stepsOf(declaration).flatMap((step) => {
    const empty = step.required.filter((field) => {
      if (!(field in EMPTY)) {
        log.warn('No rule says when a required field is empty', { field });
      }
      return EMPTY[field]?.(editor) ?? false;
    });
    const issues: StepIssue[] = [
      ...empty.map(field => missing(field, t)),
      ...(STEP_RULES[step.name]?.({ editor, t }) ?? []),
      ...step.fields.filter(field => server[field]).map((field): StepIssue => ({
        ...missing(field, t), kind: 'error', blocking: false, message: server[field].join(' '),
      })),
    ];
    return issues.map(issue => ({ ...issue, step: step.name }));
  });
}

/** Whether the author has put anything in a step yet. */
const STARTED: Partial<Record<StepName, (editor: UseProblemEditorReturn) => boolean>> = {
  basics: editor => !EMPTY.title(editor) || !EMPTY.description(editor),
  function: editor => !EMPTY.function_signature(editor) || !EMPTY.reference_solution(editor),
  tests: editor => !EMPTY.test_cases(editor),
  hints: ({ hints: { hints } }) =>
    hints.variable_fade.content.mappings.length > 0 ||
    hints.subgoal_highlight.content.subgoals.length > 0 ||
    !isBlank(hints.suggested_trace.content.suggested_call),
  levels: editor => editor.segmentation.isEnabled.value,
  bug: editor => !EMPTY.buggy_code(editor),
  // The limits have defaults that build on nothing
  probes: (editor) => {
    const { defaultQuestion } = probeConfigOf(editor);
    return !defaultQuestion.isBlank.value || defaultQuestion.isUnshown.value;
  },
  claim: editor =>
    !EMPTY.claim_text(editor) || !EMPTY.claim_predicate(editor) ||
    !editor.refuteConfig.counterexample.isBlank.value,
  stimulus: ({ promptConfig }) => {
    switch (promptConfig.displayMode.value) {
      case 'image':
        return !isBlank(promptConfig.imageUrl.value);
      case 'terminal':
        return promptConfig.runs.value.some(run => run.interactions.some(({ text }) => !isBlank(text)));
      default:
        return promptConfig.calls.testCases.value.some(row => !isBlankRow(row));
    }
  },
  question: editor =>
    !EMPTY.question_text(editor) || editor.mcqOptions.options.value.some(({ text }) => !isBlank(text)),
};

export const isStarted = (step: StepName, editor: UseProblemEditorReturn): boolean =>
  STARTED[step]?.(editor) ?? true;

export interface StepVerdict {
  state: 'todo' | 'stale' | 'error';
  status: string;
}

/**
 * What is not right about a step that has everything it needs. Advice: it never
 * blocks a save, because a run comes and goes and the server takes the values.
 */
export const VERDICTS: Partial<Record<
  StepName,
  (editor: UseProblemEditorReturn, runner: UseReferenceRunnerReturn, t: Translate) => StepVerdict | null
>> = {
  tests: (editor, { summary: { value: { failed } } }, t) => failed > 0 ? {
    state: 'error',
    status: t('admin.authoring.status.testsFail', {
      count: editor.testCases.testCases.value.length, failed,
    }),
  } : null,
  claim: (_editor, { claimResult: { value: result } }, t) => {
    if (result && (!result.ok || result.predicate_error)) {
      return { state: 'error', status: t('admin.authoring.status.problems', { count: 1 }, 1) };
    }
    return result?.ok && result.claim_holds
      ? { state: 'stale', status: t('admin.authoring.status.claimHolds') }
      : null;
  },
  // Grading uses an example only when it has both an explanation and segments
  levels: ({ segmentation: { config, isEnabled } }, _runner, t) => {
    const count = Object.values(config.examples).filter(({ prompt, segments }) =>
      isBlank(prompt) || segments.every(isBlank)).length;
    return isEnabled.value && count > 0
      ? { state: 'todo', status: t('admin.authoring.status.examplesEmpty', { count }, count) }
      : null;
  },
};

/** What a finished step says under its name; others say "Ready". */
export const READY_TEXT: Partial<Record<
  StepName,
  (editor: UseProblemEditorReturn, runner: UseReferenceRunnerReturn, t: Translate) => string
>> = {
  function: (_editor, _runner, t) => t('admin.authoring.status.matchesSignature'),
  tests: (editor, { summary: { value: { notRun } } }, t) => {
    const count = editor.testCases.testCases.value.length;
    return t(`admin.authoring.status.${notRun > 0 ? 'testsNotRun' : 'testsPass'}`, { count }, count);
  },
  hints: (editor, _runner, t) => {
    const { hints } = editor.hints;
    const offered = supportsSuggestedTrace(editor.programmingLanguage.value)
      ? [hints.variable_fade, hints.subgoal_highlight, hints.suggested_trace]
      : [hints.variable_fade, hints.subgoal_highlight];
    const on = offered.filter(hint => hint.is_enabled).length;
    return on > 0
      ? t('admin.authoring.status.hintsOn', { on, total: offered.length })
      : t('admin.authoring.status.optionalOff');
  },
  levels: (editor, _runner, t) =>
    t(`admin.authoring.status.${editor.segmentation.isEnabled.value ? 'on' : 'optionalOff'}`),
  bug: (_editor, _runner, t) => t('admin.authoring.status.differsFromReference'),
  probes: (editor, _runner, t) =>
    t(`admin.authoring.probes.modes.${probeConfigOf(editor).probeMode.value}.label`),
  claim: (_editor, _runner, t) => t('admin.authoring.status.claimSet'),
  stimulus: ({ promptConfig }, _runner, t) => {
    if (promptConfig.displayMode.value === 'image') {
      return t('admin.authoring.status.imageSet');
    }
    const [key, { length: count }] = promptConfig.displayMode.value === 'terminal'
      ? ['runsShown', promptConfig.runs.value]
      : ['callsShown', promptConfig.calls.testCases.value];
    return t(`admin.authoring.status.${key}`, { count }, count);
  },
  question: ({ mcqOptions: { options: { value: { length: count } } } }, _runner, t) =>
    t('admin.authoring.status.options', { count }, count),
};
