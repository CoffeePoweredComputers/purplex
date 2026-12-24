<template>
  <section class="embed-panel">
    <div class="section-header">
      <div class="section-label">
        {{ problem.title || $t('embed.codeLabel') }}
      </div>
      <HintButton
        :problem-slug="problem.slug"
        :current-attempts="attempts"
        :programming-language="language"
        :active-hint-types="Object.keys(hintsByType)"
        @hint-used="onHintUsed"
        @hint-toggled="onHintToggled"
        @remove-all-hints="removeAllHints"
        @clear-all-hints="removeAllHints"
      />
    </div>
    <Editor
      ref="editor"
      :value="displayedCode"
      :markers="subgoalMarkers"
      :language="language ?? 'python'"
      height="auto"
      width="100%"
      :min-lines="4"
      :max-lines="30"
      :extra-lines="1"
      :read-only="true"
    />
  </section>

  <SuggestedTraceOverlay
    v-for="(overlay, index) in suggestedTraceOverlays"
    :key="`overlay-${index}`"
    v-bind="overlay.props"
    :solution-code="code"
    @open-pytutor="openPyTutor"
    @close="removeHint('suggested_trace')"
  />

  <PyTutorModal
    :is-visible="pyTutorUrl !== ''"
    :python-tutor-url="pyTutorUrl"
    @close="pyTutorUrl = ''"
  />
</template>

<script setup lang="ts">
/**
 * The code shown in the embed (EiPL, Refute), with the hints of the code
 * editor as in ProblemSet.vue: HintButton, the editor changes of Variable
 * Fade and Subgoal Highlight, and Suggested Trace with Python Tutor.
 *
 * The hint endpoints are on the embed allowlist, scoped to the embed's
 * problem; there is no course or problem set to pass (the API counts the
 * visitor's attempts on the problem, all of them made in this embed).
 */
import { computed, ref, toRef } from 'vue'
import { useI18n } from 'vue-i18n'
import Editor from '@/features/editor/Editor.vue'
import HintButton from '@/components/HintButton.vue'
import SuggestedTraceOverlay from '@/components/hints/SuggestedTraceOverlay.vue'
import PyTutorModal from '@/modals/PyTutorModal.vue'
import type { ActivityProblem } from '@/components/activities/types'
import { useEditorHints } from '@/composables/useEditorHints'
import { useNotification } from '@/composables/useNotification'
import { commentPrefixFor, supportsSuggestedTrace } from '@/composables/useProgrammingLanguages'
import { log } from '@/utils/logger'

const props = defineProps<{
  problem: ActivityProblem
  /** Graded attempts in this visit; a new one may unlock hints. */
  attempts: number
}>()

const emit = defineEmits<{
  /** The visitor opened a hint of this type (sent with the next submission). */
  (e: 'hint-used', hintType: string): void
}>()

interface HintToggle {
  hintType: string
  isActive: boolean
  hintData: Record<string, unknown>
}

interface Overlay {
  component: string
  props: Record<string, unknown>
}

const { t } = useI18n()
const { notify } = useNotification()

const editor = ref(null)
const code = computed(() => props.problem.reference_solution || '')
const language = computed(() => props.problem.programming_language ?? null)
const pyTutorUrl = ref('')

const {
  modifiedCode,
  subgoalMarkers,
  hasActiveHints,
  hintsByType,
  activeOverlays,
  applyHint,
  removeHint,
  removeAllHints,
} = useEditorHints(editor, toRef(() => code.value), {
  commentPrefix: () => commentPrefixFor(language.value),
})

const displayedCode = computed(() => (hasActiveHints.value ? modifiedCode.value : code.value))

// Suggested Trace runs Python Tutor: only for languages it traces.
const suggestedTraceOverlays = computed<Overlay[]>(() => {
  if (!supportsSuggestedTrace(language.value)) {
    return []
  }
  return (activeOverlays.value as Overlay[]).filter(
    overlay => overlay?.component === 'SuggestedTraceOverlay'
  )
})

function onHintUsed(event: { hintType: string }): void {
  emit('hint-used', event.hintType)
}

async function onHintToggled(event: HintToggle): Promise<void> {
  const ok = event.isActive
    ? await applyHint(event.hintType, event.hintData)
    : await removeHint(event.hintType)
  if (!ok) {
    log.warn('Embed hint could not be toggled', { hintType: event.hintType })
    if (event.isActive) {
      notify.error(t('problems.hintButton.applyFailed'), t('problems.hintButton.applyFailedDetail'))
    }
  }
}

function openPyTutor(url: string): void {
  pyTutorUrl.value = url
}
</script>

<style scoped>
.embed-panel {
  background: var(--color-bg-panel);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-md);
  display: flex;
  flex-direction: column;
  text-align: left;
}

.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spacing-md);
  padding: var(--spacing-md) var(--spacing-lg);
  background: var(--color-bg-section);
  border-bottom: 1px solid var(--color-bg-input);
  border-radius: var(--radius-lg) var(--radius-lg) 0 0;
}

.section-label {
  font-size: var(--font-size-base);
  font-weight: 600;
  color: var(--color-text-primary);
}
</style>
