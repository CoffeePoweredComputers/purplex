<template>
  <div class="probeable-spec-input">
    <!-- Section Header -->
    <div class="section-header">
      <div class="section-label">
        {{ $t('problems.probeableSpec.sectionLabel') }}
      </div>
    </div>

    <!-- Standard per-type instructions (boilerplate for every probeable spec problem) -->
    <p class="probe-instructions">
      {{ $t('problems.probeableSpec.instructions') }}
    </p>

    <!-- Probe Panel -->
    <ProbePanel
      :function-name="functionName"
      :probe-status-class="probeStatusClass"
      :probe-count-display="probeCountDisplay"
      :probe-status-text="probeStatusHint"
      :probe-rule="probeRule"
      :probe-params="parameters"
      :args-line="argsLine"
      :line-error="lineError"
      :can-probe="canProbe"
      :can-ask="canAsk"
      :is-executing="probing"
      :has-valid-inputs="hasValidInputs"
      :input-errors="inputErrors"
      :probe-history="probeHistory"
      :probe-error="probeError"
      :is-duplicate="isDuplicate"
      :cached-result="cachedResult"
      :format-function-call="formatFunctionCall"
      :format-output="formatOutput"
      :language="problem?.programming_language"
      @execute-probe="executeProbe"
      @update-args="setArgsLine"
      @touch-args="markArgsTouched"
    />

    <!-- NL Description Input -->
    <div class="section-header description-section-header">
      <div class="section-label">
        {{ $t('problems.probeableSpec.describeFunction') }}
      </div>
    </div>
    <span
      v-if="draftSaved"
      class="draft-indicator"
      role="status"
      aria-live="polite"
    >{{ $t('problems.submission.draftSaved') }}</span>
    <div
      id="promptEditor"
      class="prompt-editor-wrapper"
      tabindex="-1"
    >
      <Editor
        ref="editorRef"
        v-model:value="inputValue"
        lang="text"
        mode="text"
        height="100px"
        width="100%"
        :show-gutter="false"
        :wrap="true"
        :placeholder="placeholder"
      />
    </div>
    <p
      v-if="tooShort && !disabled"
      class="min-length-note"
    >
      {{ $t('problems.submission.minLength', { count: minLength }) }}
    </p>
    <button
      id="submitButton"
      class="submit-button"
      :disabled="disabled || !isValid"
      :aria-busy="disabled"
      :aria-label="disabled ? $t('problems.submission.submittingWait') : (isValid ? $t('problems.submission.submitSolution') : $t('problems.submission.minLength', { count: minLength }))"
      @click="handleSubmit"
    >
      <span
        v-if="!disabled"
        class="button-text"
      >{{ $t('problems.submission.submitSolution') }}</span>
      <div
        v-if="disabled"
        class="loading-content"
        role="status"
        aria-live="polite"
      >
        <div
          class="bouncing-dots"
          aria-hidden="true"
        >
          <span class="dot" />
          <span class="dot" />
          <span class="dot" />
        </div>
        <span class="visually-hidden">{{ $t('problems.submission.submittingWait') }}</span>
      </div>
    </button>

    <!-- Asks once, never refuses -->
    <ConfirmDialog
      :visible="reminderVisible"
      :title="$t('problems.probe.reminder.title')"
      :message="$t('problems.probe.reminder.message')"
      :confirm-label="$t('problems.probe.reminder.confirm')"
      confirm-variant="warning"
      @confirm="acceptReminder"
      @cancel="declineReminder"
    />
  </div>
</template>

<script setup lang="ts">
/**
 * ProbeableSpecInput - Input component for Probeable Spec activities.
 *
 * Combines:
 * - Probe panel: Ask the client (the reference solution) questions
 * - NL textarea: Write the specification, which an LLM converts to code
 */
import { computed, ref, watch } from 'vue'
import Editor from '@/features/editor/Editor.vue'
import ProbePanel from './shared/ProbePanel.vue'
import { type ProbeReminderOutcome, useAskFirstReminder } from './shared/useAskFirstReminder'
import { useProbeState } from './shared/useProbeState'
import ConfirmDialog from '../../ui/ConfirmDialog.vue'
import type { ActivityProblem } from '../types'

interface Props {
  /** User's input description (v-model) */
  modelValue: string
  /** Current problem data */
  problem: ActivityProblem
  /** Whether input is disabled (during submission) */
  disabled?: boolean
  /** Whether draft has been saved */
  draftSaved?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  disabled: false,
  draftSaved: false,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
  (e: 'submit', probeReminder: ProbeReminderOutcome): void
}>()

const editorRef = ref<InstanceType<typeof Editor> | null>(null)

// Use probe state composable
const {
  probing,
  probeError,
  probeHistory,
  argsLine,
  functionName,
  parameters,
  canProbe,
  canAsk,
  probeCountDisplay,
  probeRule,
  probeStatusHint,
  reminderDue,
  probeStatusClass,
  hasValidInputs,
  inputErrors,
  lineError,
  isDuplicate,
  cachedResult,
  executeProbe,
  formatFunctionCall,
  formatOutput,
  setArgsLine,
  markArgsTouched,
} = useProbeState(() => props.problem, { isSubmitting: () => props.disabled })

const placeholder = computed(() => props.problem?.input_config?.placeholder || '')

// NL editor logic
const inputValue = computed({
  get: () => props.modelValue,
  set: (value: string) => emit('update:modelValue', value),
})

const minLength = computed(() => props.problem?.input_config?.min_length ?? 10)
const answerLength = computed(() => (props.modelValue?.trim() || '').length)
const tooShort = computed(() => answerLength.value < minLength.value)

const isValid = computed(() => {
  const maxLength = props.problem?.input_config?.max_length ?? 1000
  return !tooShort.value && answerLength.value <= maxLength
})

const { reminderVisible, requestSubmit, acceptReminder, declineReminder, resetReminder } =
  useAskFirstReminder(() => reminderDue.value, outcome => emit('submit', outcome))

watch(() => props.problem?.slug, resetReminder)

function handleSubmit() {
  if (!props.disabled) {
    requestSubmit()
  }
}
</script>

<style scoped>
/*
 * Styles for Probeable Spec input component
 * Combines probe panel with NL description input
 */

/* Container for proper positioning */
.probeable-spec-input {
  position: relative;
}

/* Section Header */
.section-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: var(--spacing-md) var(--spacing-lg);
  background: var(--color-bg-section);
  border-bottom: 1px solid var(--color-bg-input);
  margin-bottom: var(--spacing-sm);
}

.section-label {
  font-size: var(--font-size-base);
  font-weight: 600;
  color: var(--color-text-secondary);
}

/* Standard per-type instruction line (muted helper text) */
.probe-instructions {
  margin: 0 var(--spacing-lg) var(--spacing-sm);
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
  line-height: 1.5;
  text-align: left;
}

.description-section-header {
  margin-top: var(--spacing-lg);
}

/* Draft Indicator */
.draft-indicator {
  position: absolute;
  top: var(--spacing-sm);
  right: var(--spacing-lg);
  color: var(--color-success);
  font-size: var(--font-size-xs);
  font-weight: 600;
  animation: fadeIn 0.3s ease;
}

@keyframes fadeIn {
  from {
    opacity: 0;
    transform: translateY(-5px);
  }

  to {
    opacity: 1;
    transform: translateY(0);
  }
}

/* NL Editor Wrapper */
.prompt-editor-wrapper {
  padding: 0;
  background: var(--color-bg-input);
  border: 2px solid var(--color-border);
  margin: var(--spacing-md) var(--spacing-xl);
  margin-bottom: 0;
  border-radius: var(--radius-base);
  overflow: hidden;
  transition: var(--transition-base);
}

.prompt-editor-wrapper:hover {
  border-color: var(--color-accent);
}

/* How long the answer must be, while it is too short to submit */
.min-length-note {
  margin: var(--spacing-sm) var(--spacing-xl) 0;
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
  text-align: left;
}

/* Submit Button */
.submit-button {
  margin: var(--spacing-md) var(--spacing-xl) var(--spacing-sm);
  width: calc(100% - calc(var(--spacing-xl) * 2));
  padding: var(--spacing-md) var(--spacing-xl);
  background: var(--gradient-primary);
  color: var(--color-text-on-filled);
  border: none;
  border-radius: var(--radius-base);
  font-size: var(--font-size-base);
  font-weight: 600;
  cursor: pointer;
  transition: var(--transition-base);
  box-shadow: var(--shadow-accent);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--spacing-sm);
}

.submit-button:disabled {
  background: var(--color-bg-disabled);
  cursor: not-allowed;
  opacity: 0.7;
}

.submit-button:hover:not(:disabled) {
  box-shadow: 0 6px 20px var(--color-accent-glow);
}

/* Loading Animation */
.loading-content {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--spacing-xs);
}

.bouncing-dots {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: var(--spacing-sm);
}

.dot {
  width: 10px;
  height: 10px;
  background: var(--color-text-primary);
  border-radius: var(--radius-circle);
  animation: bounce 1.4s infinite ease-in-out both;
}

.dot:nth-child(1) {
  animation-delay: -0.32s;
}

.dot:nth-child(2) {
  animation-delay: -0.16s;
}

@keyframes bounce {
  0%, 80%, 100% {
    transform: scale(0);
    opacity: 0.5;
  }

  40% {
    transform: scale(1);
    opacity: 1;
  }
}

/* Accessibility */
.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
  border: 0;
}
</style>
