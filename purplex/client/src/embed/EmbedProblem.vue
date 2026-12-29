<template>
  <div
    class="embed-problem"
    :class="{ 'is-narrow': narrow, 'is-growing': growFrame }"
  >
    <!-- Narrow frame: the two panes become two tabs -->
    <div
      v-if="narrow"
      class="embed-tabs"
      role="tablist"
      :aria-label="problem.title || $t('embed.tabs.label')"
    >
      <button
        v-for="tab in TABS"
        :id="`embed-tab-${tab}`"
        :key="tab"
        type="button"
        role="tab"
        class="embed-tab"
        :class="{ active: activeTab === tab }"
        :aria-selected="activeTab === tab"
        :aria-controls="`embed-pane-${tab}`"
        :tabindex="activeTab === tab ? 0 : -1"
        @click="activeTab = tab"
        @keydown.left.prevent="switchTab"
        @keydown.right.prevent="switchTab"
      >
        {{ $t(`embed.tabs.${tab}`) }}
      </button>
    </div>

    <!-- Left: what to look at and the answer input -->
    <div
      v-show="!narrow || activeTab === 'problem'"
      id="embed-pane-problem"
      ref="workPane"
      class="embed-pane embed-pane--work"
      v-bind="paneAttrs('problem')"
    >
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

      <section class="embed-panel embed-input">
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
    </div>

    <!-- Right: the results, in place from the start -->
    <div
      v-show="!narrow || activeTab === 'results'"
      id="embed-pane-results"
      class="embed-pane embed-pane--results"
      v-bind="paneAttrs('results')"
    >
      <LtiGradeStatus
        v-if="ltiGrade"
        :fetch-grade="ltiGrade"
        :graded="attempts"
      />

      <!-- refute-result falls through to RefuteFeedback (FeedbackSelector's root) -->
      <FeedbackSelector
        v-if="submitting || feedback"
        :activity-type="problem.problem_type"
        v-bind="{ ...feedbackProps, ...embedFeedbackOptions }"
        :notches="6"
        :reference-code="feedbackProps.segmentation?.reference_code || ''"
        :segmentation-enabled="problem.feedback_config?.show_segmentation === true"
        :programming-language="problem.programming_language ?? null"
        :is-loading="submitting"
        :title="$t('problems.problemSet.submissionResults')"
      />
      <section
        v-else
        class="embed-panel embed-results-empty"
      >
        <div class="section-header">
          <div class="section-label">
            {{ $t('problems.problemSet.submissionResults') }}
          </div>
        </div>
        <p class="embed-results-empty-text">
          {{ $t('embed.results.empty') }}
        </p>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * One problem in the embed: what to look at and the answer input on the
 * left, the results on the right, with the same components ProblemSet.vue
 * uses for each problem type. No history or navigation in the embed.
 *
 * The two panes fill the frame and scroll inside themselves; the page never
 * changes height. The results pane is there from the start: an empty state,
 * then the grading state, then the feedback. In a narrow frame the panes are
 * two tabs, and the Results tab opens when grading finishes.
 *
 * With `growFrame` (PrairieLearn) the host is asked for a taller frame when
 * the left pane does not fit, so its submit button is never below the fold.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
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
import type { ProbeReminderOutcome } from '../components/activities/inputs/shared/useAskFirstReminder'
import { starterCode } from '../components/activities/inputs/shared/starterCode'
import type { EmbedBridge } from '@/composables/useEmbedBridge'
import type {
  FunctionTableDisplayData,
  TerminalDisplayData,
  UnifiedSubmissionResult,
} from '@/types'
import EmbedCodePanel from './EmbedCodePanel.vue'
import { EMBED_MESSAGE_KEYS } from './embedErrors'
import { NARROW_FRAME_QUERY } from './embedLayout'
import { feedbackFor } from './embedResults'
import type { LtiGrade } from './embedSession'
import { restorableAnswer } from './embedState'
import LtiGradeStatus from './LtiGradeStatus.vue'
import { useFrameGrowth } from './useFrameGrowth'
import { useEmbedSubmission } from './useEmbedSubmission'

const props = defineProps<{
  problem: ActivityProblem
  bridge: Pick<EmbedBridge, 'reportScore' | 'sendEvent' | 'hostState' | 'growFrame'>
  /** PrairieLearn embeds: fetches the signed score of a graded submission. */
  scoreToken?: (submissionId: string) => Promise<string | null>
  /** LTI embeds: asks whether the course site has the grade. */
  ltiGrade?: () => Promise<LtiGrade>
  /** Ask the host for a taller frame when the problem does not fit. */
  growFrame?: boolean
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

const TABS = ['problem', 'results'] as const
type Tab = (typeof TABS)[number]

const activeTab = ref<Tab>('problem')
const narrow = ref(false)
let narrowQuery: MediaQueryList | null = null

function onNarrowChange(): void {
  narrow.value = narrowQuery?.matches ?? false
}

onMounted(() => {
  narrowQuery = window.matchMedia?.(NARROW_FRAME_QUERY) ?? null
  onNarrowChange()
  narrowQuery?.addEventListener('change', onNarrowChange)
})

const workPane = ref<HTMLElement | null>(null)
if (props.growFrame) {
  useFrameGrowth(workPane, height => props.bridge.growFrame(height))
}

/** Tab panel roles, only while the panes are tabs. */
function paneAttrs(tab: Tab): Record<string, string> {
  return narrow.value ? { role: 'tabpanel', 'aria-labelledby': `embed-tab-${tab}` } : {}
}

/** Arrow keys move between the two tabs (WAI-ARIA tabs pattern). */
function switchTab(event: KeyboardEvent): void {
  activeTab.value = activeTab.value === 'problem' ? 'results' : 'problem'
  const tablist = (event.currentTarget as HTMLElement | null)?.parentElement
  tablist?.querySelector<HTMLElement>(`#embed-tab-${activeTab.value}`)?.focus()
}

/**
 * Trims of the shared feedback components that make no sense in the embed,
 * passed through FeedbackSelector as attributes: no "Next Problem" (EiPL,
 * Prompt: Feedback.vue), and no read-only copy of the code the visitor just
 * submitted, which is still in the editor on the left (Debug-fix, Probeable
 * Code: CodeSubmissionFeedback.vue). Defaults keep the app unchanged.
 */
const embedFeedbackOptions = computed<Record<string, boolean>>(() => {
  switch (props.problem.problem_type) {
    case 'eipl':
    case 'prompt':
      return { showNextProblem: false }
    case 'debug_fix':
    case 'probeable_code':
      return { showSubmittedCode: false }
    default:
      return {}
  }
})

const { t } = useI18n()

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
} = useEmbedSubmission({
  bridge: props.bridge,
  scoreToken: props.scoreToken,
})

// A graded attempt may unlock hints; in a narrow frame, show its results.
watch(feedback, (graded) => {
  if (graded) {
    attempts.value += 1
    if (narrow.value) {
      activeTab.value = 'results'
    }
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

/**
 * Put back the answer a SPLICE host kept for this visitor (embedState.ts),
 * whenever the host's reply arrives: the page never waits for it. Only an
 * untouched input takes it (empty, or the starting code of Debug-fix
 * and of Probeable Code in Java and C), and
 * only before the first submission, so it never overwrites the visitor.
 */
function untouched(): boolean {
  const start = props.problem.input_config?.initial_code || starterCode(props.problem, t)
  return answer.value === '' || answer.value === start
}

watch(
  () => props.bridge.hostState.value,
  (state) => {
    const restored = restorableAnswer(state, props.problem)
    if (restored !== null && attempts.value === 0 && !submitting.value && untouched()) {
      answer.value = restored
    }
  },
  { immediate: true }
)

/**
 * PrairieLearn embeds: show the student's last graded submission again, its
 * answer in the input and its result in the results pane. Nothing is reported
 * to the host for it. False when the student has already started: their work
 * is not overwritten.
 */
function restore(last: UnifiedSubmissionResult): boolean {
  if (attempts.value > 0 || submitting.value || submissionProblem.value || !untouched()) {
    return false
  }
  answer.value = last.user_input ?? ''
  feedback.value = feedbackFor(props.problem, last, answer.value)
  return true
}
defineExpose({ restore })

function onHintUsed(hintType: string): void {
  attemptHints.value = new Set([...attemptHints.value, hintType])
}

function onSubmit(probeReminder?: ProbeReminderOutcome): void {
  const hints = [...attemptHints.value]
  attemptHints.value = new Set()
  void submit(props.problem, answer.value.trim(), hints, probeReminder)
}

onBeforeUnmount(() => {
  narrowQuery?.removeEventListener('change', onNarrowChange)
  dispose()
})
</script>

<style scoped>
/* Two panes side by side, each filling the frame's height and scrolling
   inside itself. */
.embed-problem {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  gap: var(--spacing-sm);
  flex: 1;
  min-height: 0;
}

.embed-problem.is-narrow {
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: auto minmax(0, 1fr);
}

.embed-pane {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
  min-height: 0;
  overflow-y: auto;

  /* Scrolling past a pane's end does not scroll the host page. */
  overscroll-behavior: contain;
}

/*
 * Nothing in a pane shrinks to the pane's height: the pane scrolls instead.
 * The feedback components' roots clip their overflow, so a shrunk root would
 * hide every test result below the fold with no way to reach it.
 */
.embed-pane > * {
  flex-shrink: 0;
}

/* Tabs (narrow frame), styled like the version pills of CorrectnessModal */
.embed-tabs {
  display: flex;
  gap: var(--spacing-xs);
}

.embed-tab {
  flex: 1;
  padding: var(--spacing-xs) var(--spacing-sm);
  background: var(--color-bg-input);
  color: var(--color-text-primary);
  border: 2px solid transparent;
  font-weight: 600;
}

.embed-tab:hover {
  background: var(--color-bg-hover);
}

.embed-tab.active {
  border-color: var(--color-accent);
  background: var(--color-bg-hover);
}

.embed-panel {
  flex: 0 0 auto;
  background: var(--color-bg-panel);
  border-radius: var(--radius-lg);
  overflow: hidden;
  box-shadow: var(--shadow-md);
  display: flex;
  flex-direction: column;
  text-align: left;
}

/*
 * The answer input takes the rest of the pane, and its editor grows to fill
 * it instead of keeping the input's fixed height (300px code, 100px prose).
 * With a zero basis the editor's own height no longer counts. It never gets
 * smaller than 6rem, and a code editor never smaller than half the frame, so
 * a long description above cannot squeeze the code into a few lines; the
 * pane scrolls instead.
 * Ace re-measures itself when its element resizes (vue3-ace-editor).
 */
.embed-input {
  flex: 1 0 auto;
}

.embed-input > :deep(.description-input),
.embed-input > :deep(.debug-fix-input),
.embed-input > :deep(.probeable-code-input),
.embed-input > :deep(.probeable-spec-input),
.embed-input :deep(.code-editor-wrapper),
.embed-input :deep(.prompt-editor-wrapper) {
  display: flex;
  flex: 1 0 auto;
  flex-direction: column;
}

.embed-input :deep(.code-editor-wrapper) > .ace_editor,
.embed-input :deep(.prompt-editor-wrapper) > .ace_editor {
  flex: 1 0 0;
  min-height: 6rem;
}

.embed-input :deep(.code-editor-wrapper) > .ace_editor {
  min-height: max(6rem, 50vh);
}

/* A frame that grows with its content: a height of its own for the code
   editor (the input's), since half the frame would grow along with it. */
.embed-problem.is-growing .embed-input :deep(.code-editor-wrapper) > .ace_editor {
  min-height: 300px;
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
  flex: 0 0 auto;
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

.embed-pane--results {
  text-align: left;
}

.embed-results-empty {
  flex: 1 0 auto;
}

.embed-results-empty-text {
  margin: auto;
  padding: var(--spacing-lg);
  color: var(--color-text-primary);
  text-align: center;
}
</style>
