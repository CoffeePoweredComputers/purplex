<template>
  <div class="tests">
    <div class="au-bar">
      <button
        id="tests_add"
        type="button"
        class="au-button"
        data-testid="tests-add"
        @click="addTest"
      >
        {{ t('admin.authoring.tests.add') }}
      </button>
      <button
        type="button"
        class="au-button"
        data-testid="tests-fill"
        :aria-disabled="!canFill"
        @click="canFill && runner.fillExpected()"
      >
        {{ t(`admin.authoring.tests.${runner.running.value === 'fill' ? 'running' : 'fill'}`) }}
      </button>
      <button
        type="button"
        class="au-button primary"
        data-testid="tests-run"
        :aria-disabled="!canRun"
        @click="canRun && runner.runTests()"
      >
        {{ t(`admin.authoring.tests.${runner.running.value === 'tests' ? 'running' : 'run'}`) }}
      </button>
      <template v-if="!hasReference">
        <span class="needs-reference">{{ t('admin.authoring.tests.needsReference') }}</span>
        <button
          type="button"
          class="au-link"
          @click="authoring.openNeed('reference')"
        >
          {{ t('admin.authoring.tests.goToReference') }}
        </button>
      </template>
    </div>

    <div
      v-if="runner.pendingCount.value > 0"
      class="au-banner info"
      data-testid="tests-pending"
    >
      <span>{{ t('admin.authoring.tests.pending', { count: runner.pendingCount.value }, runner.pendingCount.value) }}</span>
      <button
        type="button"
        class="au-button small"
        data-testid="tests-fill-confirm"
        @click="runner.confirmFill"
      >
        {{ t('admin.authoring.tests.confirm') }}
      </button>
      <button
        type="button"
        class="au-button small"
        data-testid="tests-fill-discard"
        @click="runner.discardFill"
      >
        {{ t('admin.authoring.tests.discard') }}
      </button>
    </div>
    <p
      v-if="runError"
      class="au-banner wrong"
      role="alert"
      data-testid="tests-error"
    >
      {{ runError }}
    </p>
    <p
      v-for="message in editor.serverErrors.value.test_cases"
      :key="message"
      class="au-banner wrong"
      role="alert"
    >
      {{ message }}
    </p>
    <div
      v-if="isTooWide"
      class="au-banner info"
      data-testid="tests-hide-pane-hint"
    >
      <span>{{ t('admin.authoring.tests.tooWide') }}</span>
      <button
        type="button"
        class="au-button small"
        @click="authoring.pane.hide"
      >
        {{ t('admin.authoring.tests.hidePane') }}
      </button>
    </div>

    <p
      v-if="rows.length === 0"
      class="none"
    >
      {{ t('admin.authoring.tests.none') }}
    </p>
    <div
      v-else
      ref="table"
      class="table"
      role="table"
      :aria-label="t('admin.authoring.sections.tests')"
      :style="{ '--test-columns': columns }"
    >
      <div
        class="grid head"
        role="row"
      >
        <span role="columnheader">#</span>
        <span
          v-for="parameter in parameters"
          :key="parameter.name"
          role="columnheader"
          class="named"
        >
          <strong class="au-mono">{{ parameter.name }}</strong>
          <span class="au-mono">{{ tests.getTypeLabel(parameter.type) }}</span>
        </span>
        <span
          role="columnheader"
          class="named"
        >
          <strong>{{ t('admin.authoring.tests.expected') }}</strong>
          <span class="au-mono">{{ tests.getTypeLabel(returnType) }}</span>
        </span>
        <strong role="columnheader">{{ t('admin.authoring.tests.description') }}</strong>
        <strong role="columnheader">{{ t('admin.authoring.tests.studentsSee') }}</strong>
        <strong role="columnheader">{{ t('admin.authoring.tests.result') }}</strong>
        <span role="columnheader">
          <span class="sr-only">{{ t('admin.authoring.tests.removeColumn') }}</span>
        </span>
      </div>

      <div
        v-for="(row, index) in rows"
        :key="keyOf(row)"
        class="test"
        :data-testid="`test-row-${index}`"
      >
        <div
          class="grid"
          role="row"
        >
          <strong role="rowheader">{{ index + 1 }}</strong>
          <div
            v-for="(parameter, i) in parameters"
            :key="i"
            role="cell"
          >
            <input
              :id="`test_${index}_input_${i}`"
              type="text"
              spellcheck="false"
              autocomplete="off"
              :data-testid="`test-${index}-input-${i}`"
              :aria-label="cellLabel(index, parameter.name)"
              :value="tests.getParameterDisplayValue(row, i)"
              :placeholder="tests.getParameterPlaceholder(parameter.type)"
              :class="['au-mono', classAt(`test_${index}_input_${i}`)]"
              @input="tests.updateParameterValue(row, i, ($event.target as HTMLInputElement).value)"
            >
          </div>
          <div role="cell">
            <input
              :id="`test_${index}_expected`"
              type="text"
              spellcheck="false"
              autocomplete="off"
              :data-testid="`test-${index}-expected`"
              :aria-label="cellLabel(index, t('admin.authoring.tests.expected'))"
              :value="runner.pendingFor(index) ?? tests.getExpectedDisplay(row)"
              :placeholder="tests.getOutputPlaceholder(returnType)"
              :class="['au-mono', { pending: runner.pendingFor(index) !== null }, classAt(`test_${index}_expected`)]"
              @input="tests.updateExpected(row, ($event.target as HTMLInputElement).value)"
            >
          </div>
          <div role="cell">
            <input
              v-model="row.description"
              type="text"
              :data-testid="`test-${index}-description`"
              :aria-label="cellLabel(index, t('admin.authoring.tests.description'))"
            >
          </div>
          <div role="cell">
            <select
              :value="visibilityOf(row)"
              :data-testid="`test-${index}-visibility`"
              :aria-label="cellLabel(index, t('admin.authoring.tests.studentsSee'))"
              @change="setVisibility(row, ($event.target as HTMLSelectElement).value as Visibility)"
            >
              <option
                v-for="visibility in VISIBILITIES"
                :key="visibility"
                :value="visibility"
              >
                {{ t(`admin.authoring.tests.visibility.${visibility}`) }}
              </option>
            </select>
          </div>
          <span
            role="cell"
            :class="['result', resultOf(index).kind]"
            :data-testid="`test-${index}-result`"
          >{{ resultOf(index).text }}</span>
          <div role="cell">
            <button
              type="button"
              class="au-button square"
              :data-testid="`test-${index}-remove`"
              :aria-label="t('admin.authoring.tests.remove', { number: index + 1 })"
              @click="tests.removeTestCase(index)"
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

    <p
      v-if="rows.length > 0"
      class="au-note"
    >
      {{ t('admin.authoring.tests.counts', counts) }}
    </p>
  </div>
</template>

<script setup lang="ts">
/** The test cases as a table with a column per parameter of the signature. */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import type { TestCaseDisplay } from '../../../../types'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const tests = props.editor.testCases
const { runner } = props.authoring

const rows = tests.testCases
const parameters = computed(() => props.editor.signature.functionParameters.value)
const returnType = computed(() => props.editor.signature.returnType.value)

/** A row stays the same element when one above it is removed. */
const keys = new WeakMap<object, number>()
let lastKey = 0
function keyOf(row: TestCaseDisplay): number {
  if (!keys.has(row)) {
    keys.set(row, ++lastKey)
  }
  return keys.get(row) as number
}

async function addTest() {
  tests.addTestCase(parameters.value.length)
  const index = rows.value.length - 1
  await nextTick()
  const first = parameters.value.length > 0 ? 'input_0' : 'expected'
  document.getElementById(`test_${index}_${first}`)?.focus()
}

function cellLabel(index: number, column: string): string {
  return `${t('admin.authoring.tests.testNumber', { number: index + 1 })}: ${column}`
}

function classAt(focusId: string) {
  const issue = props.authoring.issueAt(focusId)
  return { 'is-missing': issue?.kind === 'missing', 'is-wrong': issue?.kind === 'error' }
}

// ===== WHAT STUDENTS SEE =====

const VISIBILITIES = ['example', 'visible', 'hidden'] as const
type Visibility = typeof VISIBILITIES[number]

function visibilityOf(row: TestCaseDisplay): Visibility {
  // A stored test may be both: students then do not see it
  return row.is_hidden ? 'hidden' : row.is_sample ? 'example' : 'visible'
}

function setVisibility(row: TestCaseDisplay, visibility: Visibility) {
  Object.assign(row, {
    is_hidden: visibility === 'hidden', is_sample: visibility === 'example',
  })
}

const counts = computed(() => {
  const count = { example: 0, visible: 0, hidden: 0 }
  rows.value.forEach(row => count[visibilityOf(row)]++)
  return count
})

// ===== RUNNING =====

const hasReference = computed(() => props.editor.form.form.reference_solution.trim() !== '')
const isIdle = computed(() => runner.running.value === null)
const canRun = computed(() =>
  isIdle.value && hasReference.value && rows.value.length > 0 &&
  !props.authoring.blockingIssues.value.some(issue => issue.field === 'test_cases'))
const canFill = computed(() =>
  isIdle.value && hasReference.value && rows.value.some(row =>
    !String(row.expected_output ?? '').trim() &&
    parameters.value.every((_, i) => tests.getParameterDisplayValue(row, i).trim())))
const runError = computed(() => runner.errors.value.tests ?? runner.errors.value.fill)

function resultOf(index: number): { kind: string; text: string } {
  const result = runner.resultFor(index)
  if (!result) {
    return { kind: 'not-run', text: t('admin.authoring.tests.notRun') }
  }
  return result.isSuccessful
    ? { kind: 'passed', text: t('admin.authoring.tests.pass') }
    : { kind: 'failed', text: t('admin.authoring.tests.fail') }
}

/** What is wrong with a test, and what a failed run gave. */
function messagesOf(index: number): string[] {
  const prefix = `test_${index}_`
  const messages = props.authoring.issues.value
    .filter(issue => issue.kind === 'error' && issue.focusId.startsWith(prefix))
    .map(issue => issue.message)
  const result = runner.resultFor(index)
  if (result && !result.isSuccessful) {
    messages.push(result.error
      ? result.error
      : t('admin.authoring.tests.got', { value: tests.formatForInput(result.actual_output) }))
  }
  return [...new Set(messages)]
}

// ===== WIDTH =====

/** Number, students see, result, remove; and the gaps and padding of a row. */
const FIXED_WIDTHS = ['20px', '104px', '66px', '34px']
const FIXED_WIDTH = 224
const CELL_GAP = 6
const ROW_PADDING = 20
/** A character of the cells' font, and what a field adds around its text */
const CHARACTER_WIDTH = 7.9
const FIELD_PADDING = 24

const weightOf = (type: string): number =>
  /^(list|dict|set|tuple|str)\b/i.test(type) ? 2 : 1

const weights = computed(() => [
  ...parameters.value.map(parameter => weightOf(parameter.type)),
  weightOf(returnType.value),
])
const columns = computed(() => {
  const [number, visibility, result, remove] = FIXED_WIDTHS
  const values = weights.value.map(weight => `minmax(56px, ${weight}fr)`).join(' ')
  return `${number} ${values} minmax(56px, 1fr) ${visibility} ${result} ${remove}`
})

const table = ref<HTMLElement | null>(null)
const tableWidth = ref(0)
const observer = typeof ResizeObserver === 'undefined'
  ? null
  : new ResizeObserver(([entry]) => {
    tableWidth.value = entry.contentRect.width
  })
watch(table, (element) => {
  observer?.disconnect()
  if (element) {
    tableWidth.value = element.clientWidth
    observer?.observe(element)
  }
}, { flush: 'post' })
onBeforeUnmount(() => observer?.disconnect())

/** Whether a value is longer than its field while the pane takes up the room. */
const isTooWide = computed(() => {
  if (tableWidth.value === 0 || props.authoring.pane.hidden.value) {
    return false
  }
  const gaps = (weights.value.length + FIXED_WIDTHS.length) * CELL_GAP
  const free = tableWidth.value - FIXED_WIDTH - gaps - ROW_PADDING
  // One more share for the description
  const share = free / (weights.value.reduce((sum, weight) => sum + weight, 0) + 1)
  return rows.value.some(row => weights.value.some((weight, i) => {
    const text = i < parameters.value.length
      ? tests.getParameterDisplayValue(row, i)
      : tests.getExpectedDisplay(row)
    return text.length * CHARACTER_WIDTH + FIELD_PADDING > Math.max(56, weight * share)
  }))
})
</script>

<style scoped>
.tests {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
  min-height: 0;
  padding: 4px;
}

.needs-reference {
  font-weight: 600;
}

.none {
  padding: var(--spacing-lg);
  margin: 0;
  font-weight: 600;
  color: var(--color-text-primary);
  background: var(--color-bg-panel);
  border: 2px solid var(--color-border);
  border-radius: var(--radius-lg);
}

.table {
  --test-columns: none;

  min-height: 0;
  overflow: auto;
  background: var(--color-bg-panel);
  border: 2px solid var(--color-border);
  border-radius: var(--radius-lg);
}

.grid {
  display: grid;
  grid-template-columns: var(--test-columns);
  gap: 6px;
  align-items: center;
}

.head {
  position: sticky;
  top: 0;
  z-index: 1;
  align-items: end;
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

.test {
  padding: 5px 10px;
}

.test + .test {
  border-top: 2px solid var(--color-border);
}

.authoring .test input,
.authoring .test select {
  padding: 5px 6px;
  font-size: 0.8125rem;
}

.authoring .test input.pending {
  background: var(--color-info-bg);
  border-color: var(--color-info);
}

.result {
  font-size: 0.8125rem;
  font-weight: 700;
}

.result.passed {
  color: var(--color-success-text);
}

.result.failed {
  color: var(--color-error-text);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
}
</style>
