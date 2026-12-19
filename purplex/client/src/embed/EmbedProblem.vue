<template>
  <div class="embed-problem">
    <!-- The code to explain (EiPL), as in ProblemSet.vue's editor section -->
    <section class="embed-panel">
      <div class="section-header">
        <div class="section-label">
          {{ problem.title || $t('embed.codeLabel') }}
        </div>
      </div>
      <Editor
        :value="problem.reference_solution || ''"
        :language="problem.programming_language ?? 'python'"
        height="auto"
        width="100%"
        :min-lines="4"
        :max-lines="30"
        :extra-lines="1"
        :read-only="true"
      />
    </section>

    <section class="embed-panel">
      <InputSelector
        v-model="answer"
        :activity-type="problem.problem_type"
        :problem="problem"
        :disabled="submitting"
        @submit="onSubmit"
      />
    </section>

    <p
      v-if="submissionProblem"
      class="embed-message"
      :class="submissionProblem === 'limit' ? 'is-error' : 'is-warning'"
      role="alert"
    >
      {{ $t(messageKey) }}
    </p>

    <section
      v-if="submitting || feedback"
      class="embed-feedback"
    >
      <FeedbackSelector
        :activity-type="problem.problem_type"
        v-bind="feedbackProps"
        :notches="6"
        :reference-code="problem.reference_solution || ''"
        :segmentation-enabled="problem.feedback_config?.show_segmentation === true"
        :programming-language="problem.programming_language ?? null"
        :is-loading="submitting"
        :title="$t('problems.problemSet.submissionResults')"
      />
    </section>
  </div>
</template>

<script setup lang="ts">
/**
 * One problem in the embed: what to look at, the answer input and the
 * feedback, with the same components ProblemSet.vue uses. No hints, history
 * or navigation in the embed.
 */
import { computed, onBeforeUnmount, ref } from 'vue'
import Editor from '@/features/editor/Editor.vue'
import InputSelector from '@/components/activities/InputSelector.vue'
import FeedbackSelector from '@/components/activities/FeedbackSelector.vue'
import type {
  ActivityProblem,
  CodeResult,
  SegmentationData,
  TestResultDisplay,
} from '@/components/activities/types'
import type { EmbedBridge } from '@/composables/useEmbedBridge'
import { EMBED_MESSAGE_KEYS } from './embedErrors'
import { useEmbedSubmission } from './useEmbedSubmission'

const props = defineProps<{
  problem: ActivityProblem
  bridge: Pick<EmbedBridge, 'reportScore' | 'sendEvent'>
}>()

const answer = ref('')
const {
  submitting,
  feedback,
  problem: submissionProblem,
  submit,
  dispose,
} = useEmbedSubmission({ bridge: props.bridge })

const messageKey = computed(() => {
  const kind = submissionProblem.value
  if (kind === 'failed' || kind === 'timeout') {
    return `embed.errors.${kind}`
  }
  return kind ? EMBED_MESSAGE_KEYS[kind] : ''
})

// The feedback components take the raw handler rows, as in ProblemSet.vue
// (their declared prop types are narrower than what is passed there too).
const feedbackProps = computed(() => ({
  progress: feedback.value?.progress ?? 0,
  codeResults: (feedback.value?.codeResults ?? []) as unknown as CodeResult[],
  testResults: (feedback.value?.testResults ?? []) as unknown as TestResultDisplay[],
  userPrompt: feedback.value?.userPrompt ?? '',
  segmentation: (feedback.value?.segmentation ?? null) as SegmentationData | null,
}))

function onSubmit(): void {
  void submit(props.problem, answer.value.trim())
}

onBeforeUnmount(dispose)
</script>

<style scoped>
.embed-problem {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
}

.embed-panel {
  background: var(--color-bg-panel);
  border-radius: var(--radius-lg);
  overflow: hidden;
  box-shadow: var(--shadow-md);
  display: flex;
  flex-direction: column;
  text-align: left;
}

.section-header {
  display: flex;
  align-items: center;
  padding: var(--spacing-md) var(--spacing-lg);
  background: var(--color-bg-section);
  border-bottom: 1px solid var(--color-bg-input);
}

.section-label {
  font-size: var(--font-size-base);
  font-weight: 600;
  color: var(--color-text-primary);
}

.embed-message {
  margin: 0;
  padding: var(--spacing-md) var(--spacing-lg);
  border-radius: var(--radius-base);
  text-align: left;
}

.embed-message.is-warning {
  background: var(--color-warning-bg);
  color: var(--color-warning-text);
  border: 1px solid var(--color-warning-border);
}

.embed-message.is-error {
  background: var(--color-error-bg);
  color: var(--color-error-text);
  border: 1px solid var(--color-error-border);
}

.embed-feedback {
  text-align: left;
}
</style>
