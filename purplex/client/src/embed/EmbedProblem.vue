<template>
  <div class="embed-problem">
    <!-- What to look at, as in ProblemSet.vue's left panel -->
    <section
      v-if="display.show_image"
      class="embed-panel"
    >
      <div class="section-header">
        <div class="section-label">
          {{ $t('problems.problemSet.problemImage') }}
        </div>
      </div>
      <div class="problem-image-wrapper">
        <img
          v-if="display.image_url"
          :src="display.image_url"
          :alt="display.image_alt_text || $t('problems.problemSet.problemImageAlt')"
          class="problem-image"
        >
        <p v-else>
          {{ $t('problems.problemSet.noImageConfigured') }}
        </p>
      </div>
    </section>

    <section
      v-else-if="display.show_terminal"
      class="embed-panel"
    >
      <div class="section-header">
        <div class="section-label">
          {{ $t('problems.problemSet.terminalInteraction') }}
        </div>
      </div>
      <TerminalDisplay :runs="display.display_data?.runs ?? []" />
    </section>

    <section
      v-else-if="display.show_function_table"
      class="embed-panel"
    >
      <div class="section-header">
        <div class="section-label">
          {{ $t('problems.problemSet.functionCallTable') }}
        </div>
      </div>
      <FunctionCallTable
        :function-name="problem.function_name ?? ''"
        :function-signature="problem.function_signature ?? ''"
        :language="problem.programming_language ?? null"
        :calls="display.display_data?.calls ?? []"
      />
    </section>

    <!-- MCQ shows its question in its input -->
    <section
      v-else-if="display.show_reference_code === false && problem.problem_type !== 'mcq'"
      class="embed-panel"
    >
      <div class="section-header">
        <div class="section-label">
          {{ problem.title || $t('problems.problemSet.question') }}
        </div>
      </div>
      <!-- eslint-disable vue/no-v-html -- instructor-authored markdown, rendered by marked() and sanitised by DOMPurify -->
      <div
        v-if="problem.description"
        class="problem-description"
        v-html="descriptionHtml"
      />
      <!-- eslint-enable vue/no-v-html -->
      <p
        v-else
        class="problem-description"
      >
        {{ $t('problems.problemSet.noQuestionText') }}
      </p>
    </section>

    <!-- The code to explain (EiPL) or to refute, with the code hints -->
    <EmbedCodePanel
      v-else-if="problem.reference_solution"
      :problem="problem"
      :attempts="attempts"
      @hint-used="onHintUsed"
    />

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
      <!-- refute-result falls through to RefuteFeedback (FeedbackSelector's root) -->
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
 * feedback, with the same components ProblemSet.vue uses for each problem
 * type. No history or navigation in the embed.
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import FunctionCallTable from '@/components/ui/FunctionCallTable.vue'
import TerminalDisplay from '@/components/ui/TerminalDisplay.vue'
import InputSelector from '@/components/activities/InputSelector.vue'
import FeedbackSelector from '@/components/activities/FeedbackSelector.vue'
import type {
  ActivityProblem,
  CodeResult,
  DisplayConfig,
  SegmentationData,
  TestResultDisplay,
} from '@/components/activities/types'
import type { EmbedBridge } from '@/composables/useEmbedBridge'
import type { FunctionTableDisplayData, TerminalDisplayData } from '@/types'
import EmbedCodePanel from './EmbedCodePanel.vue'
import { EMBED_MESSAGE_KEYS } from './embedErrors'
import { useEmbedSubmission } from './useEmbedSubmission'

const props = defineProps<{
  problem: ActivityProblem
  bridge: Pick<EmbedBridge, 'reportScore' | 'sendEvent'>
}>()

/** Prompt's display data: terminal runs or a function-call table. */
type EmbedDisplay = Omit<DisplayConfig, 'display_data'> & {
  display_data?: Partial<TerminalDisplayData & FunctionTableDisplayData>
}

const display = computed(() => (props.problem.display_config ?? {}) as EmbedDisplay)
// Sanitised: the embed page is public and anonymous, and marked passes raw
// HTML (event handlers, scripts) through.
const descriptionHtml = computed(() =>
  DOMPurify.sanitize(marked(props.problem.description || '', { breaks: true, async: false }))
)

const answer = ref('')
const attempts = ref(0)
// Hints opened since the last submission, sent with the next one.
const attemptHints = ref<Set<string>>(new Set())

const {
  submitting,
  feedback,
  problem: submissionProblem,
  submit,
  dispose,
} = useEmbedSubmission({ bridge: props.bridge })

// A graded attempt may unlock hints.
watch(feedback, (graded) => {
  if (graded) {
    attempts.value += 1
  }
})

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
  mcqResult: feedback.value?.mcqResult ?? null,
  refuteResult: feedback.value?.refuteResult ?? null,
}))

function onHintUsed(hintType: string): void {
  attemptHints.value = new Set([...attemptHints.value, hintType])
}

function onSubmit(): void {
  const hints = [...attemptHints.value]
  attemptHints.value = new Set()
  void submit(props.problem, answer.value.trim(), hints)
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

.problem-image-wrapper {
  display: flex;
  justify-content: center;
  padding: var(--spacing-lg);
}

.problem-image {
  max-width: 100%;
  height: auto;
  border-radius: var(--radius-base);
}

.problem-description {
  margin: 0;
  padding: var(--spacing-lg);
  color: var(--color-text-primary);
  line-height: 1.6;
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
