<template>
  <div class="au-bar">
    <button
      id="call_add"
      type="button"
      class="au-button small"
      data-testid="calls-add"
      @click="addCall"
    >
      {{ t('admin.authoring.stimulus.addCall') }}
    </button>
    <button
      type="button"
      class="au-button small"
      data-testid="calls-copy"
      :aria-disabled="copyable.length === 0"
      @click="copyFromTests"
    >
      {{ t('admin.authoring.stimulus.copyCalls') }}
    </button>
    <button
      type="button"
      class="au-button small"
      data-testid="calls-fill"
      :aria-disabled="!canFill"
      @click="canFill && runner.fillReturns()"
    >
      {{ t(`admin.authoring.${runner.running.value === 'returns' ? 'tests.running' : 'stimulus.fill'}`) }}
    </button>
    <span
      v-if="!hasReference"
      class="reason"
    >{{ t('admin.authoring.stimulus.needsReference') }}</span>
  </div>
  <p
    v-if="runner.errors.value.returns"
    class="au-banner wrong"
    role="alert"
    data-testid="calls-error"
  >
    {{ runner.errors.value.returns }}
  </p>

  <div
    v-if="rows.length > 0"
    class="table"
    role="table"
    :aria-label="t('admin.authoring.stimulus.modes.function_table')"
    :style="{ '--call-columns': columns }"
  >
    <div
      class="grid head"
      role="row"
    >
      <span
        v-for="parameter in parameters"
        :key="parameter.name"
        role="columnheader"
        class="named"
      >
        <strong class="au-mono">{{ parameter.name }}</strong>
        <span class="au-mono">{{ calls.getTypeLabel(parameter.type) }}</span>
      </span>
      <span
        role="columnheader"
        class="named"
      >
        <strong>{{ t('admin.authoring.stimulus.returns') }}</strong>
        <span class="au-mono">{{ calls.getTypeLabel(returnType) }}</span>
      </span>
      <span
        role="columnheader"
        :aria-label="t('admin.authoring.tests.removeColumn')"
      />
    </div>
    <div
      v-for="(row, index) in rows"
      :key="index"
      class="call"
      :data-testid="`call-row-${index}`"
    >
      <div
        class="grid"
        role="row"
      >
        <div
          v-for="(parameter, i) in parameters"
          :key="i"
          role="cell"
        >
          <input
            :id="`call_${index}_input_${i}`"
            type="text"
            spellcheck="false"
            autocomplete="off"
            :data-testid="`call-${index}-input-${i}`"
            :aria-label="cellLabel(index, parameter.name)"
            :value="calls.getParameterDisplayValue(row, i)"
            :placeholder="calls.getParameterPlaceholder(parameter.type)"
            :class="['au-mono', classAt(`call_${index}_input_${i}`)]"
            @input="calls.updateParameterValue(row, i, ($event.target as HTMLInputElement).value)"
          >
        </div>
        <div role="cell">
          <input
            :id="`call_${index}_expected`"
            type="text"
            spellcheck="false"
            autocomplete="off"
            :data-testid="`call-${index}-return`"
            :aria-label="cellLabel(index, t('admin.authoring.stimulus.returns'))"
            :value="calls.getExpectedDisplay(row)"
            :placeholder="calls.getOutputPlaceholder(returnType)"
            :class="['au-mono', classAt(`call_${index}_expected`)]"
            @input="calls.updateExpected(row, ($event.target as HTMLInputElement).value)"
          >
        </div>
        <div role="cell">
          <button
            :id="`call_${index}_remove`"
            type="button"
            class="au-button square"
            :data-testid="`call-${index}-remove`"
            :aria-label="t('admin.authoring.stimulus.removeCall', { number: index + 1 })"
            @click="calls.removeTestCase(index)"
          >
            ×
          </button>
        </div>
      </div>
      <p
        v-for="message in messagesOf(index)"
        :key="message"
        class="au-message wrong"
      >
        {{ message }}
      </p>
    </div>
  </div>

  <div class="preview">
    <span class="au-label">{{ t('admin.authoring.stimulus.preview') }}</span>
    <div class="shown">
      <FunctionCallTable
        data-testid="stimulus-preview"
        :function-name="editor.extractFunctionName() || 'f'"
        :function-signature="editor.form.form.function_signature"
        :language="editor.languageKey.value"
        :calls="shown"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
/** The calls students are shown, as a table with a column per parameter. */
import { computed, nextTick } from 'vue'
import { useI18n } from 'vue-i18n'
import { isBlankRow } from '../../../../composables/admin/authoringRules'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import FunctionCallTable from '../../../ui/FunctionCallTable.vue'
import { weightOf } from './columnWeight'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const { calls, functionCalls } = props.editor.promptConfig
const { runner } = props.authoring

const rows = calls.testCases
const parameters = computed(() => props.editor.signature.functionParameters.value)
const returnType = computed(() => props.editor.signature.returnType.value)

const columns = computed(() => [
  ...parameters.value.map(({ type }) => type), returnType.value,
].map(type => `minmax(56px, ${weightOf(type)}fr)`).join(' ') + ' 34px')

/** The complete ones: an empty field would look like None. */
const shown = computed(() => functionCalls.value.filter((_, index) => {
  const { inputs = [], expected_output: returned } = rows.value[index]
  return [...inputs, returned].every(value => String(value ?? '').trim())
}))

async function addCall() {
  calls.addTestCase(parameters.value.length)
  await nextTick()
  const first = parameters.value.length > 0 ? 'input_0' : 'expected'
  document.getElementById(`call_${rows.value.length - 1}_${first}`)?.focus()
}

// ===== FROM THE TESTS =====

/**
 * Complete tests that students may see and that are not shown yet. Compared by
 * value: the same list may be written with other spaces.
 */
const copyable = computed(() => {
  const { testCases, convertForBackend } = props.editor.testCases
  const present = new Set(functionCalls.value.map(call =>
    JSON.stringify([call.args, call.return_value])))
  const values = convertForBackend(parameters.value, returnType.value)
    .map(test => JSON.stringify([test.inputs, test.expected_output]))
  return testCases.value.filter((row, index) =>
    !row.is_hidden && !present.has(values[index]) && values.indexOf(values[index]) === index &&
    [...parameters.value.map((_, i) => row.inputs?.[i]), row.expected_output]
      .every(value => String(value ?? '').trim()))
})

function copyFromTests() {
  if (copyable.value.length === 0) {
    return
  }
  const copied = copyable.value.map(({ inputs, expected_output, stored }) => ({
    inputs: [...inputs ?? []],
    expected_output,
    description: '',
    is_hidden: false,
    is_sample: false,
    // The values themselves, where the text cannot tell them
    stored: stored && {
      inputs: stored.inputs.map(value => value && { ...value, moved: true }),
      expected_output: stored.expected_output && { ...stored.expected_output, moved: true },
    },
  }))
  calls.setTestCases([...rows.value.filter(row => !isBlankRow(row)), ...copied]
    .map((row, order) => ({ ...row, order })))
}

// ===== FROM THE REFERENCE =====

const hasReference = computed(() => props.editor.form.form.reference_solution.trim() !== '')
const canFill = computed(() =>
  runner.running.value === null && hasReference.value && runner.canFillReturns.value)

// ===== WHAT IS WRONG =====

function cellLabel(index: number, column: string): string {
  return `${t('admin.authoring.stimulus.call', { number: index + 1 })}: ${column}`
}

function classAt(focusId: string) {
  const issue = props.authoring.issueAt(focusId)
  return { 'is-missing': issue?.kind === 'missing', 'is-wrong': issue?.kind === 'error' }
}

function messagesOf(index: number): string[] {
  return [...new Set(props.authoring.issues.value
    .filter(issue => issue.kind === 'error' && issue.focusId.startsWith(`call_${index}_`))
    .map(issue => issue.message))]
}
</script>

<style scoped>
.reason {
  font-weight: 600;
}

.table {
  --call-columns: none;

  flex: 0 1 auto;
  min-height: 120px;
  overflow: auto;
  background: var(--color-bg-panel);
  border: 2px solid var(--color-border);
  border-radius: var(--radius-lg);
}

.grid {
  display: grid;
  grid-template-columns: var(--call-columns);
  gap: 6px;
  align-items: center;
}

.head {
  position: sticky;
  top: 0;
  z-index: 1;
  padding: 7px 10px;
  font-size: 0.8125rem;
  background: var(--color-bg-section);
  border-bottom: 2px solid var(--color-border);
}

.named {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.named > * {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.call {
  padding: 5px 10px;
}

.call + .call {
  border-top: 2px solid var(--color-border);
}

.preview {
  flex: none;
}

.shown {
  max-height: 150px;
  overflow-y: auto;
}
</style>
