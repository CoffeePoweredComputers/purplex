<template>
  <div class="question-section">
    <div>
      <label
        class="au-label"
        for="question_text"
      >{{ t('admin.authoring.fields.question_text') }}</label>
      <textarea
        id="question_text"
        v-model="mcq.questionText.value"
        class="text"
        data-testid="authoring-field-question_text"
        :placeholder="t('admin.authoring.mcq.questionPlaceholder')"
        :class="{ 'is-missing': !mcq.questionText.value.trim() }"
      />
      <p
        v-for="message in serverErrors.question_text"
        :key="message"
        class="au-message wrong"
        role="alert"
      >
        {{ message }}
      </p>
    </div>

    <div
      class="options"
      role="group"
      :aria-label="t('admin.authoring.fields.options')"
    >
      <div
        class="grid head"
        aria-hidden="true"
      >
        <span>{{ t('admin.authoring.mcq.correct') }}</span>
        <span>{{ t('admin.authoring.mcq.optionColumn') }}</span>
        <span>{{ t('admin.authoring.mcq.explanation') }}</span>
        <span />
      </div>
      <div
        v-for="(option, index) in mcq.options.value"
        :key="option.id"
        class="grid option"
        :data-testid="`option-${index}`"
      >
        <label class="au-check">
          <input
            :id="`option_${index}_correct`"
            :type="mcq.marksSeveral.value ? 'checkbox' : 'radio'"
            name="correct_option"
            :data-testid="`option-${index}-correct`"
            :aria-label="t('admin.authoring.mcq.isCorrect', { letter: optionLetter(index) })"
            :checked="Boolean(option.is_correct)"
            @change="mcq.markCorrect(index)"
          >
          <span>{{ optionLetter(index) }}</span>
        </label>
        <textarea
          :id="`option_${index}_text`"
          v-model="option.text"
          :data-testid="`option-${index}-text`"
          :aria-label="t('admin.authoring.mcq.option', { letter: optionLetter(index) })"
          :placeholder="t('admin.authoring.mcq.optionPlaceholder')"
          :class="{ 'is-missing': !option.text.trim() }"
        />
        <textarea
          v-model="option.explanation"
          :data-testid="`option-${index}-explanation`"
          :aria-label="t('admin.authoring.mcq.explanationOf', { letter: optionLetter(index) })"
          :placeholder="t(`admin.authoring.mcq.${option.is_correct ? 'explanationPlaceholder' : 'explanationUnseen'}`)"
        />
        <button
          type="button"
          class="au-button square"
          :data-testid="`option-${index}-remove`"
          :aria-label="t('admin.authoring.mcq.removeOption', { letter: optionLetter(index) })"
          :aria-disabled="!mcq.canRemove.value"
          @click="mcq.removeOption(index)"
        >
          ×
        </button>
      </div>
    </div>

    <div class="au-bar">
      <button
        id="option_add"
        type="button"
        class="au-button small"
        data-testid="option-add"
        :aria-disabled="!mcq.canAddMore.value"
        @click="addOption"
      >
        {{ t('admin.authoring.mcq.addOption') }}
      </button>
      <span class="count">{{ t('admin.authoring.mcq.count', { count: mcq.options.value.length, max: MAX_OPTIONS }) }}</span>
      <span
        v-if="correctIssue"
        :class="['au-message', correctIssue.kind === 'error' ? 'wrong' : 'missing']"
        data-testid="options-message"
      >{{ correctIssue.message }}</span>
    </div>
    <p
      v-for="message in [...serverErrors.options ?? [], ...serverErrors.allow_multiple ?? []]"
      :key="message"
      class="au-banner wrong"
      role="alert"
    >
      {{ message }}
    </p>

    <div class="au-bar choices">
      <label class="au-check">
        <input
          id="allow_multiple"
          v-model="mcq.allowMultiple.value"
          type="checkbox"
          data-testid="authoring-field-allow_multiple"
        >
        <span>{{ t('admin.authoring.fields.allow_multiple') }}</span>
      </label>
      <label class="au-check">
        <input
          id="shuffle_options"
          v-model="mcq.shuffleOptions.value"
          type="checkbox"
          data-testid="authoring-field-shuffle_options"
        >
        <span>{{ t('admin.authoring.fields.shuffle_options') }}</span>
      </label>
    </div>
    <p class="au-note">
      {{ t('admin.authoring.mcq.explanationNote') }}
    </p>
  </div>
</template>

<script setup lang="ts">
/** A multiple choice question: its text, its options and which are correct. */
import { computed, nextTick } from 'vue'
import { useI18n } from 'vue-i18n'
import { optionLetter } from '../../../../composables/admin/authoringRules'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import { MAX_OPTIONS } from '../../../../composables/admin/useMcqOptions'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const mcq = props.editor.mcqOptions
const serverErrors = computed(() => props.editor.serverErrors.value)

/** What is wrong with which options are correct. */
const correctIssue = computed(() =>
  props.authoring.issueAt('option_0_correct') ?? props.authoring.issueAt('allow_multiple'))

async function addOption() {
  if (!mcq.canAddMore.value) {
    return
  }
  mcq.addOption()
  await nextTick()
  document.getElementById(`option_${mcq.options.value.length - 1}_text`)?.focus()
}
</script>

<style scoped>
.question-section {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  padding: 4px;
}

.text {
  height: 60px;
}

.options {
  display: flex;
  flex: 0 1 auto;
  flex-direction: column;
  gap: 6px;
  min-height: 120px;
  overflow-y: auto;
}

.grid {
  display: grid;
  flex: none;
  grid-template-columns: 74px minmax(0, 1fr) minmax(0, 1fr) 36px;
  gap: var(--spacing-sm);
  align-items: center;
}

.head {
  position: sticky;
  top: 0;
  z-index: 1;
  font-size: 0.8125rem;
  font-weight: 700;
  background: var(--color-bg-main);
}

.option textarea {
  height: 50px;
}

.count {
  font-size: 0.8125rem;
  font-weight: 600;
}

.authoring .au-bar .au-message {
  margin: 0;
}

.choices {
  gap: var(--spacing-sm) 28px;
}
</style>
