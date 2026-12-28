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
import { log } from '../../utils/logger';
import { chosenType, parseDefSignature, validateSignatureForm } from '../../utils/signatureForm';
import { parseSignatureText } from '../../utils/signatureText';
import { getLanguageInfo, supportsSuggestedTrace } from '../useProgrammingLanguages';
import type { UseArgValuesReturn } from './useArgValues';
import type { HintTabType } from './useHintsConfig';
import type { UseProbeConfigReturn } from './useProbeConfig';
import type { UseProblemEditorReturn } from './useProblemEditor';
import type { UseReferenceRunnerReturn } from './useReferenceRunner';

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

function testIssues({ editor, t }: RuleContext): StepIssue[] {
  const { testCases, signature } = editor;
  const parameters = signature.functionParameters.value;
  const returnType = signature.returnType.value;

  return testCases.testCases.value.flatMap((row, index) => {
    const label = t('admin.authoring.tests.testNumber', { number: index + 1 });
    const issue = (
      kind: StepIssue['kind'], blocking: boolean, message: string, focusId: string,
    ): StepIssue => ({ field: 'test_cases', kind, blocking, label, message, focusId });
    const found: StepIssue[] = [];

    parameters.forEach((parameter, i) => {
      const focusId = `test_${index}_input_${i}`;
      // A stored row may be shorter than the signature: nothing was typed there
      const isShown = row.id === undefined || i < (row.inputs?.length ?? 0);
      const message = testCases.getParameterValidationError(row, i, parameters);
      if (message) {
        found.push(issue('error', !testCases.isStoredInput(row, i, parameter.type), message, focusId));
      } else if (isShown && isBlank(row.inputs?.[i])) {
        found.push(issue(
          'missing', true,
          t('admin.authoring.issues.missing', { field: parameter.name }), focusId,
        ));
      }
    });

    const focusId = `test_${index}_expected`;
    const message = testCases.getOutputValidationError(row, returnType);
    if (message) {
      found.push(issue('error', !testCases.isStoredOutput(row, returnType), message, focusId));
    } else if (isBlank(row.expected_output)) {
      found.push(issue(
        'missing', true,
        t('admin.authoring.issues.missing', { field: t('admin.authoring.tests.expected') }), focusId,
      ));
    }

    for (const text of testCases.getServerErrors(index)) {
      found.push(issue('error', false, text, `test_${index}_input_0`));
    }
    return found;
  });
}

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

const STEP_RULES: Partial<Record<StepName, (context: RuleContext) => StepIssue[]>> = {
  function: signatureIssues,
  tests: testIssues,
  hints: hintIssues,
  levels: levelIssues,
  bug: bugIssues,
  probes: probeIssues,
  claim: claimIssues,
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
};

export const isStarted = (step: StepName, editor: UseProblemEditorReturn): boolean =>
  STARTED[step]?.(editor) ?? true;

/** What a finished step says under its name; others say "Ready". */
export const READY_TEXT: Partial<Record<
  StepName,
  (editor: UseProblemEditorReturn, runner: UseReferenceRunnerReturn, t: Translate) => string
>> = {
  function: (_editor, _runner, t) => t('admin.authoring.status.matchesSignature'),
  tests: (editor, { summary: { value: { failed, notRun } } }, t) => {
    const count = editor.testCases.testCases.value.length;
    const outcome = failed > 0 ? 'testsFail' : notRun > 0 ? 'testsNotRun' : 'testsPass';
    return t(`admin.authoring.status.${outcome}`, { count, failed }, count);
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
};
