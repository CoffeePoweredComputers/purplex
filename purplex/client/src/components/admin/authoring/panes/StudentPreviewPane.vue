<template>
  <div
    class="views"
    role="group"
    :aria-label="t('admin.authoring.pane.titles.student_preview')"
  >
    <button
      v-for="view in VIEWS"
      :key="view"
      type="button"
      :class="['view', { shown: view === shown }]"
      :aria-pressed="view === shown"
      :data-testid="`preview-${view}`"
      @click="shown = view"
    >
      {{ t(`admin.authoring.preview.${view}`) }}
    </button>
  </div>
  <div
    class="student"
    data-testid="student-preview"
  >
    <h3>{{ editor.form.form.title || t('admin.authoring.preview.noTitle') }}</h3>
    <McqInput
      v-if="shown === 'answering'"
      :key="String(mcq.allowMultiple.value)"
      v-model="answer"
      :problem="problem"
      @submit="shown = 'result'"
    />
    <McqFeedback
      v-else-if="result"
      :mcq-result="result"
    />
    <p
      v-else
      class="nothing"
    >
      {{ t('admin.authoring.preview.noResult') }}
    </p>
  </div>
  <p
    class="au-note note"
    data-testid="preview-note"
  >
    {{ note }}
  </p>
</template>

<script setup lang="ts">
/**
 * What students see of a multiple choice question, with their own components.
 * The author can answer it: nothing is sent or graded here.
 */
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { optionLetter } from '../../../../composables/admin/authoringRules'
import type { McqOption } from '../../../../composables/admin/useMcqOptions'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import McqFeedback from '../../../activities/feedback/McqFeedback.vue'
import McqInput from '../../../activities/inputs/McqInput.vue'
import type { ActivityProblem } from '../../../activities/types'

const props = defineProps<{
  editor: UseProblemEditorReturn
}>()
const { t } = useI18n()

const VIEWS = ['answering', 'result'] as const
const shown = ref<typeof VIEWS[number]>('answering')

const mcq = props.editor.mcqOptions

const options = computed<McqOption[]>(() => mcq.options.value.map((option, index) => ({
  ...option,
  text: option.text.trim() || t('admin.authoring.mcq.option', { letter: optionLetter(index) }),
})))

const problem = computed(() => ({
  slug: 'preview',
  title: props.editor.form.form.title,
  description: '',
  problem_type: 'mcq',
  function_name: '',
  function_signature: '',
  reference_solution: null,
  question_text: mcq.questionText.value.trim() || t('admin.authoring.mcq.questionPlaceholder'),
  input_config: {
    type: mcq.allowMultiple.value ? 'checkbox' : 'radio',
    options: options.value.map(({ id, text }) => ({ id, text })),
  },
}) as ActivityProblem)

// ===== THE ANSWER =====

/** As the input gives it: one id, or a JSON list of them */
const answer = ref('')

watch(() => mcq.allowMultiple.value, () => {
  answer.value = ''
})

const chosen = computed(() => {
  const ids: string[] = !answer.value
    ? []
    : mcq.allowMultiple.value ? JSON.parse(answer.value) : [answer.value]
  return options.value.filter(option => ids.includes(option.id))
})

/** The result as the server grades it: right minus wrong, of all that are right. */
const result = computed(() => {
  const correct = options.value.filter(option => option.is_correct)
  if (correct.length === 0) {
    return null
  }
  const selected = chosen.value.length > 0 ? chosen.value : correct
  const right = selected.filter(option => option.is_correct).length
  const share = Math.max(0, right - (selected.length - right)) / correct.length
  return {
    is_correct: right === correct.length && selected.length === right,
    score: Math.trunc(share * 100),
    selected_option: selected[0],
    selected_options: selected,
    correct_option: correct[0],
    correct_options: correct,
  }
})

const note = computed(() => {
  if (shown.value === 'result') {
    return t(`admin.authoring.preview.${chosen.value.length > 0 ? 'yourAnswer' : 'rightAnswer'}`)
  }
  return [
    t(`admin.authoring.preview.${mcq.allowMultiple.value ? 'chooseSeveral' : 'chooseOne'}`),
    t(`admin.authoring.preview.${mcq.shuffleOptions.value ? 'shuffled' : 'inOrder'}`),
  ].join(' ')
})
</script>

<style scoped>
.views {
  display: flex;
  flex: none;
}

.view {
  padding: 7px 14px;
  font: inherit;
  font-weight: 600;
  color: var(--color-text-primary);
  cursor: pointer;
  background: var(--color-bg-panel);
  border: 2px solid var(--color-border);
}

.view:first-child {
  border-radius: var(--radius-base) 0 0 var(--radius-base);
}

.view:last-child {
  border-radius: 0 var(--radius-base) var(--radius-base) 0;
}

.view.shown {
  color: var(--color-info-text);
  background: var(--color-info-bg);
  border-color: var(--color-accent);
}

.student {
  /* Holds the input's hidden radio buttons, which would lengthen the page */
  position: relative;
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  background: var(--color-bg-panel);
  border: 2px solid var(--color-border);
  border-radius: var(--radius-lg);
}

.student h3 {
  padding: var(--spacing-md) var(--spacing-xl) var(--spacing-sm);
  margin: 0;
  font-size: 1rem;
  font-weight: 700;
  color: var(--color-text-primary);
}

.nothing {
  padding: var(--spacing-lg) var(--spacing-xl);
  margin: 0;
  font-weight: 600;
}

.authoring .note {
  flex: none;
  margin: 0;
}
</style>
