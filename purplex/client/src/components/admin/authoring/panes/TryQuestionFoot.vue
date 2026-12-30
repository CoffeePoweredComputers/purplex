<template>
  <div
    class="foot au-box"
    data-testid="try-question"
  >
    <strong>{{ t('admin.authoring.question.title') }}</strong>
    <div class="asking">
      <ArgCells
        class="args"
        :editor="editor"
        :call="question"
        :label="t('admin.authoring.question.title')"
        id-prefix="try_question"
        @enter="ask"
      />
      <button
        type="button"
        :class="['au-button', { primary: canAsk }]"
        data-testid="try-question-ask"
        :aria-disabled="!canAsk"
        @click="ask"
      >
        {{ t(`admin.authoring.question.${runner.running.value === 'ask' ? 'asking' : 'ask'}`) }}
      </button>
    </div>
    <div class="answer-row">
      <span
        :class="['answer', status.kind]"
        role="status"
        data-testid="try-question-result"
      >{{ status.text }}</span>
      <template v-if="runner.answer.value">
        <button
          type="button"
          class="au-link"
          data-testid="try-question-to-test"
          @click="addAsTest"
        >
          {{ t('admin.authoring.question.addAsTest') }}
        </button>
        <button
          type="button"
          class="au-link"
          data-testid="try-question-to-first"
          @click="useAsFirst"
        >
          {{ t('admin.authoring.question.useAsFirst') }}
        </button>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
/** Ask the reference solution what a student could ask it. */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { probeConfigOf } from '../../../../composables/admin/authoringRules'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import { callForDisplay } from '../../../../utils/signatureForm'
import { formatValue } from '../../../../utils/valueFormat'
import ArgCells from '../parts/ArgCells.vue'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const { question, runner } = props.authoring

const hasParameters = computed(() => question.cells.value.length > 0)
const hasReference = computed(() => props.editor.form.form.reference_solution.trim() !== '')
const canAsk = computed(() =>
  runner.running.value === null && hasReference.value && question.inOrder.value !== null)

function ask() {
  if (canAsk.value) {
    void runner.ask()
  }
}

const status = computed((): { kind: 'answered' | 'failed' | 'note'; text: string } => {
  const note = (key: string) => ({ kind: 'note' as const, text: t(`admin.authoring.question.${key}`) })
  if (!hasParameters.value) {
    return note('noParameters')
  }
  if (!hasReference.value) {
    return note('needsReference')
  }
  if (runner.errors.value.ask) {
    return { kind: 'failed', text: runner.errors.value.ask }
  }
  const answer = runner.answer.value
  if (!answer) {
    return note('answersFromReference')
  }
  const language = props.editor.languageKey.value
  const call = callForDisplay(
    question.value.value ?? {}, props.editor.form.form.function_signature, language,
  )
  return { kind: 'answered', text: `${call} → ${formatValue(answer.value, language)}` }
})

/** A visible test with the question's values and the answer it got. */
function addAsTest() {
  const { testCases } = props.editor
  const inputs = question.inOrder.value
  const answer = runner.answer.value
  if (!inputs || !answer) {
    return
  }
  testCases.addTestCase(inputs.length)
  const row = testCases.testCases.value[testCases.testCases.value.length - 1]
  inputs.forEach((value, index) => {
    testCases.updateParameterValue(row, index, testCases.formatForInput(value))
  })
  testCases.updateExpected(row, testCases.formatForInput(answer.value))
  props.authoring.openStep('tests')
}

function useAsFirst() {
  probeConfigOf(props.editor).defaultQuestion.setCells(question.cells.value)
  props.authoring.openStep('probes')
}
</script>

<style scoped>
.foot {
  flex: none;
  background: var(--color-bg-section);
}

.asking {
  display: flex;
  gap: var(--spacing-sm);
  align-items: flex-start;
  margin-top: 4px;
}

.args {
  flex: 1;
}

/* Level with the fields, below the parameters' names */
.asking > button {
  margin-top: 20px;
}

.answer-row {
  display: flex;
  gap: 10px;
  align-items: baseline;
  min-height: 24px;
  margin-top: 6px;
}

.answer {
  flex: 1;
  min-width: 0;
  max-height: 60px;
  overflow-y: auto;
  font-size: 0.8125rem;
  font-weight: 700;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.answer.answered {
  font-family: var(--font-mono);
  color: var(--color-success-text);
}

.answer.failed {
  color: var(--color-error-text);
}

.answer-row .au-link {
  flex: none;
  font-size: 0.8125rem;
}
</style>
