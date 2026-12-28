<template>
  <div class="hints">
    <div
      class="kinds"
      role="group"
      :aria-label="t('admin.authoring.sections.hints')"
    >
      <button
        v-for="kind in kinds"
        :key="kind"
        type="button"
        :class="['kind', { open: kind === open }]"
        :aria-pressed="kind === open"
        :data-testid="`hint-tab-${kind}`"
        @click="openKind(kind)"
      >
        {{ t(`admin.authoring.hints.types.${kind}`) }}
        <span class="on">{{ t(`admin.authoring.status.${state[kind].is_enabled ? 'on' : 'off'}`) }}</span>
      </button>
    </div>

    <div class="au-bar offer">
      <label class="au-check">
        <input
          type="checkbox"
          :checked="state[open].is_enabled"
          :data-testid="`hint-${open}-enabled`"
          @change="state[open].is_enabled = ($event.target as HTMLInputElement).checked"
        >
        <span>{{ t('admin.authoring.hints.offer') }}</span>
      </label>
      <label class="au-check">
        <span>{{ t('admin.authoring.hints.after') }}</span>
        <input
          type="number"
          min="0"
          :value="state[open].min_attempts"
          :data-testid="`hint-${open}-attempts`"
          @change="setAttempts($event.target as HTMLInputElement)"
        >
        <span>{{ t('admin.authoring.hints.attempts') }}</span>
      </label>
    </div>

    <template v-if="open === 'variable_fade'">
      <span class="au-label">{{ t('admin.authoring.hints.namesReplaced') }}</span>
      <div
        v-for="(mapping, index) in state.variable_fade.content.mappings"
        :key="index"
        :class="['au-row', { lit: isLit(index) }]"
        :data-testid="`hint-mapping-${index}`"
        @focusin="light(index, linesWith(mapping.from))"
      >
        <div class="mapping">
          <input
            :id="`hint_mapping_${index}_from`"
            v-model="mapping.from"
            type="text"
            spellcheck="false"
            :aria-label="t('admin.authoring.hints.nameInCode', { number: index + 1 })"
            :class="['au-mono', { 'is-missing': !mapping.from.trim() }]"
            @input="light(index, linesWith(mapping.from))"
          >
          <span aria-hidden="true">→</span>
          <input
            :id="`hint_mapping_${index}_to`"
            v-model="mapping.to"
            type="text"
            spellcheck="false"
            :aria-label="t('admin.authoring.hints.nameShown', { number: index + 1 })"
            :class="['au-mono', { 'is-missing': !mapping.to.trim() }]"
          >
          <button
            type="button"
            class="au-button square"
            :aria-label="t('admin.authoring.hints.removeName', { number: index + 1 })"
            @click="editor.hints.variableFade.removeMapping(index); unlight()"
          >
            ×
          </button>
        </div>
        <p
          v-if="mapping.from.trim() && linesWith(mapping.from).length === 0"
          class="au-message missing"
        >
          {{ t('admin.authoring.hints.notInReference', { name: mapping.from }) }}
        </p>
      </div>
      <div class="au-bar">
        <button
          type="button"
          class="au-button small"
          data-testid="hint-mapping-add"
          @click="addMapping('')"
        >
          {{ t('admin.authoring.hints.addName') }}
        </button>
        <span
          v-if="unusedNames.length > 0"
          class="from-reference"
        >{{ t('admin.authoring.hints.fromReference') }}</span>
        <button
          v-for="name in unusedNames"
          :key="name"
          type="button"
          class="au-chip au-mono name"
          @click="addMapping(name)"
        >
          {{ name }}
        </button>
      </div>
    </template>

    <template v-else-if="open === 'subgoal_highlight'">
      <!-- For the eye: each field has its own label -->
      <div
        v-if="state.subgoal_highlight.content.subgoals.length > 0"
        class="subgoal headings au-label"
        data-testid="hint-subgoal-headings"
        aria-hidden="true"
      >
        <span
          v-for="column in ['subgoal', 'from', 'to', 'explanation']"
          :key="column"
        >{{ t(`admin.authoring.hints.columns.${column}`) }}</span>
      </div>
      <div
        v-for="(subgoal, index) in state.subgoal_highlight.content.subgoals"
        :key="index"
        :class="['au-row', { lit: isLit(index) }]"
        :data-testid="`hint-subgoal-${index}`"
        @focusin="light(index, linesOf(subgoal))"
      >
        <div class="subgoal">
          <input
            :id="`hint_subgoal_${index}_title`"
            v-model="subgoal.title"
            type="text"
            :aria-label="t('admin.authoring.hints.subgoalTitle', { number: index + 1 })"
            :placeholder="t('admin.editors.eipl.subgoalTitle')"
          >
          <input
            :id="`hint_subgoal_${index}_start`"
            type="number"
            min="1"
            :value="subgoal.line_start"
            :aria-label="t('admin.authoring.hints.firstLine', { number: index + 1 })"
            :class="classAt(`hint_subgoal_${index}_start`)"
            @input="setLine(index, 'line_start', $event.target as HTMLInputElement)"
          >
          <input
            type="number"
            min="1"
            :value="subgoal.line_end"
            :aria-label="t('admin.authoring.hints.lastLine', { number: index + 1 })"
            :class="classAt(`hint_subgoal_${index}_start`)"
            @input="setLine(index, 'line_end', $event.target as HTMLInputElement)"
          >
          <input
            v-model="subgoal.explanation"
            type="text"
            :aria-label="t('admin.authoring.hints.explanation', { number: index + 1 })"
            :placeholder="t('admin.editors.eipl.subgoalExplanation')"
          >
          <button
            type="button"
            class="au-button square"
            :aria-label="t('admin.authoring.hints.removeSubgoal', { number: index + 1 })"
            @click="editor.hints.subgoalHighlight.removeSubgoal(index); unlight()"
          >
            ×
          </button>
        </div>
      </div>
      <div>
        <button
          type="button"
          class="au-button small"
          data-testid="hint-subgoal-add"
          @click="addSubgoal"
        >
          {{ t('admin.authoring.hints.addSubgoal') }}
        </button>
      </div>
    </template>

    <template v-else>
      <label
        class="au-label"
        for="hint_call"
      >{{ t('admin.authoring.hints.call') }}</label>
      <div class="au-bar call">
        <input
          id="hint_call"
          type="text"
          class="au-mono"
          spellcheck="false"
          data-testid="hint-call"
          :value="state.suggested_trace.content.suggested_call"
          :placeholder="t('admin.editors.eipl.suggestedCallPlaceholder')"
          @input="setCall(($event.target as HTMLInputElement).value)"
        >
        <button
          v-if="firstTestCall"
          type="button"
          class="au-button small"
          data-testid="hint-call-from-test"
          @click="setCall(firstTestCall)"
        >
          {{ t('admin.authoring.hints.useFirstTest') }}
        </button>
        <button
          v-if="state.suggested_trace.content.suggested_call.trim()"
          type="button"
          class="au-button small"
          data-testid="hint-call-preview"
          @click="editor.hints.suggestedTrace.openPyTutor(editor.form.form.reference_solution)"
        >
          {{ t('admin.authoring.hints.preview') }}
        </button>
      </div>
      <p
        v-if="editor.hints.functionCallError.value"
        class="au-message wrong"
      >
        {{ editor.hints.functionCallError.value }}
      </p>
      <PyTutorModal
        :is-visible="editor.hints.pyTutorVisible.value"
        :python-tutor-url="editor.hints.pyTutorUrl.value"
        @close="editor.hints.suggestedTrace.closePyTutor"
      />
    </template>

    <p
      v-for="message in problems"
      :key="message"
      class="au-message wrong"
    >
      {{ message }}
    </p>
    <p
      v-if="open !== 'suggested_trace'"
      class="au-note"
    >
      {{ t(`admin.authoring.hints.${authoring.pane.hidden.value ? 'showPane' : 'rowsLight'}`) }}
    </p>
  </div>
</template>

<script setup lang="ts">
/** The hints students can ask for: one kind at a time. */
import { computed, nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { HintTabType } from '../../../../composables/admin/useHintsConfig'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import {
  commentPrefixFor,
  getLanguageInfo,
  supportsSuggestedTrace,
} from '../../../../composables/useProgrammingLanguages'
import PyTutorModal from '../../../../modals/PyTutorModal.vue'
import { isReservedWord, signatureTypeLabel } from '../../../../utils/signatureForm'
import { formatValue } from '../../../../utils/valueFormat'
import { parsePythonLiteral } from '../../../activities/inputs/shared/pythonLiteral'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const state = props.editor.hints.hints
const language = computed(() => props.editor.languageKey.value)
const codeLines = computed(() => props.editor.form.form.reference_solution.split('\n'))

// Suggested trace runs Python Tutor: only for languages it can trace
const kinds = computed<HintTabType[]>(() => supportsSuggestedTrace(language.value)
  ? ['variable_fade', 'subgoal_highlight', 'suggested_trace']
  : ['variable_fade', 'subgoal_highlight'])
const open = computed<HintTabType>(() => {
  const active = props.editor.hints.activeTab.value
  return kinds.value.includes(active) ? active : kinds.value[0]
})

const problems = computed(() => props.authoring.issues.value
  .filter(issue => issue.hintTab === open.value)
  .map(issue => issue.message))

function classAt(focusId: string) {
  return { 'is-wrong': props.authoring.issueAt(focusId) }
}

function setAttempts(input: HTMLInputElement) {
  const value = parseInt(input.value, 10)
  if (value >= 0) {
    state[open.value].min_attempts = value
  }
  input.value = String(state[open.value].min_attempts)
}

async function focusSoon(id: string) {
  await nextTick()
  document.getElementById(id)?.focus()
}

// ===== LIT LINES =====

const litRow = ref<number | null>(null)
const isLit = (index: number) =>
  litRow.value === index && props.authoring.litLines.value.length > 0

function light(index: number, lines: number[]) {
  litRow.value = index
  props.authoring.lightLines(lines)
}

function unlight() {
  litRow.value = null
  props.authoring.lightLines([])
}

function openKind(kind: HintTabType) {
  props.editor.hints.openTab(kind)
  unlight()
}

// ===== VARIABLE FADE =====

/** The names in each line of the reference, without text in quotes and comments. */
const namesPerLine = computed<string[][]>(() => {
  const comment = commentPrefixFor(language.value)
  return codeLines.value.map((line) => {
    const code = line.replace(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'/g, '""')
    const end = comment ? code.indexOf(comment) : -1
    return (end === -1 ? code : code.slice(0, end)).match(/[A-Za-z_]\w*/g) ?? []
  })
})

function linesWith(name: string): number[] {
  return namesPerLine.value.flatMap((names, i) => names.includes(name.trim()) ? [i + 1] : [])
}

/** The words of the types a signature can have: names of nothing in the code. */
const typeWords = computed(() => new Set((getLanguageInfo(language.value)?.signature_types ?? [])
  .flatMap(type => [type, signatureTypeLabel(type, language.value)])
  .flatMap(type => type.match(/\w+/g) ?? [])))

/** Names the author can still add: used more than once and not the function's. */
const unusedNames = computed(() => {
  const all = namesPerLine.value.flat()
  const taken = new Set(state.variable_fade.content.mappings.map(({ from }) => from.trim()))
  const functionName = props.editor.extractFunctionName()
  return [...new Set(all)].filter(name =>
    all.indexOf(name) !== all.lastIndexOf(name) &&
    name !== functionName && !taken.has(name) && !typeWords.value.has(name) && !isReservedWord(name, language.value))
})

function addMapping(name: string) {
  props.editor.hints.variableFade.addMapping(name, '')
  const index = state.variable_fade.content.mappings.length - 1
  void focusSoon(`hint_mapping_${index}_${name ? 'to' : 'from'}`)
}

// ===== SUBGOALS =====

function linesOf({ line_start: start, line_end: end }: { line_start: number; line_end: number }) {
  return codeLines.value.map((_, i) => i + 1).filter(line => line >= start && line <= end)
}

function setLine(index: number, key: 'line_start' | 'line_end', input: HTMLInputElement) {
  const subgoal = state.subgoal_highlight.content.subgoals[index]
  // 0 is no line: the rules ask for one
  subgoal[key] = parseInt(input.value, 10) || 0
  light(index, linesOf(subgoal))
}

function addSubgoal() {
  const { subgoals } = state.subgoal_highlight.content
  const next = Math.min((subgoals[subgoals.length - 1]?.line_end ?? 0) + 1, codeLines.value.length)
  props.editor.hints.subgoalHighlight.addSubgoal({
    line_start: next, line_end: next, title: '', explanation: '',
  })
  void focusSoon(`hint_subgoal_${subgoals.length - 1}_title`)
}

// ===== SUGGESTED TRACE =====

/**
 * A test value in a Python call. As typed where that is Python: 2.0, a tuple
 * and a large integer do not survive as a JavaScript value. The Tests tab also
 * takes a text without quotes and JSON's true, false and null.
 */
function argument(typed: string, value: unknown): string {
  const unquoted = typed.replace(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'/g, '""')
  const isPython = parsePythonLiteral(typed) !== null && !/\b(?:true|false|null)\b/.test(unquoted)
  return typeof value !== 'string' && isPython ? typed.trim() : formatValue(value, 'python', 'call')
}

/** A call with the values of the first test, once they are all right. */
const firstTestCall = computed(() => {
  const { extractFunctionName, signature, testCases } = props.editor
  const name = extractFunctionName()
  const inputs = testCases.testCases.value[0]?.inputs
  const isWrong = props.authoring.issues.value.some(({ focusId }) => focusId.startsWith('test_0_input_'))
  if (!name || !inputs || isWrong) {
    return ''
  }
  const [{ inputs: values }] = testCases.convertForBackend(
    signature.functionParameters.value, signature.returnType.value,
  )
  return `${name}(${inputs.map((typed, i) => argument(String(typed), values[i])).join(', ')})`
})

function setCall(call: string) {
  props.editor.hints.suggestedTrace.setCall(call)
  props.editor.hints.suggestedTrace.validateCall(call, props.editor.extractFunctionName())
}
</script>

<style scoped>
.hints {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
  padding: 4px;
}

.kinds {
  display: flex;
}

.kind {
  padding: 7px 14px;
  font: inherit;
  font-weight: 600;
  color: var(--color-text-primary);
  cursor: pointer;
  background: var(--color-bg-panel);
  border: 2px solid var(--color-border);
  border-radius: 0;
}

.kind + .kind {
  margin-left: -2px;
}

.kind:first-child {
  border-radius: var(--radius-base) 0 0 var(--radius-base);
}

.kind:last-child {
  border-radius: 0 var(--radius-base) var(--radius-base) 0;
}

.kind.open {
  z-index: 1;
  color: var(--color-info-text);
  background: var(--color-info-bg);
  border-color: var(--color-accent);
}

.on {
  margin-left: 6px;
  font-size: var(--font-size-xs);
}

.offer {
  gap: 18px;
}

.mapping {
  display: grid;
  grid-template-columns: minmax(0, 0.7fr) 24px minmax(0, 1fr) 34px;
  gap: 6px;
  align-items: center;
}

.mapping > span {
  font-weight: 700;
  text-align: center;
}

.subgoal {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 62px 62px minmax(0, 1.3fr) 34px;
  gap: 6px;
  align-items: center;
}

/* Also over the display of .au-label */
.authoring .headings {
  display: grid;
  padding: 0 6px;
  margin: 0;
}

.from-reference {
  font-size: 0.8125rem;
  font-weight: 600;
}

.name {
  cursor: pointer;
}

.authoring .call input {
  flex: 1;
  width: auto;
}
</style>
