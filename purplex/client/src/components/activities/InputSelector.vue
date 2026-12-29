<template>
  <!--
    InputSelector renders the activity input component directly.
    No wrapper - the loaded component's elements become children of the parent.
    Parent (.submission-section) provides the panel chrome.
  -->
  <component
    :is="InputComponent"
    v-if="InputComponent"
    :key="activityType"
    v-model="inputValue"
    :problem="problem"
    :disabled="disabled"
    :draft-saved="draftSaved"
    @submit="(probeReminder?: ProbeReminderOutcome) => $emit('submit', probeReminder)"
  />
  <div
    v-else
    class="activity-input-fallback"
  >
    <p>{{ $t('problems.activity.unknownType', { type: activityType }) }}</p>
  </div>
</template>

<script setup lang="ts">
/**
 * InputSelector - Dynamic activity input component loader.
 *
 * Loads the appropriate input component based on the activity type.
 * Renders the component directly without any wrapper - parent provides the container.
 */
import { computed, provide } from 'vue'
import { getActivityInput, isActivityTypeRegistered } from './index'
import { PROBE_COURSE_ID } from './inputs/shared/probeCourse'
import type { ProbeReminderOutcome } from './inputs/shared/useAskFirstReminder'
import type { ActivityProblem } from './types'

interface Props {
  /** Activity type identifier (e.g., 'eipl') */
  activityType: string
  /** User's current input value (v-model) */
  modelValue: string
  /** Current problem data */
  problem: ActivityProblem
  /** Course the problem is opened in, if any */
  courseId?: string | null
  /** Whether input is disabled */
  disabled?: boolean
  /** Whether draft has been saved */
  draftSaved?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  courseId: null,
  disabled: false,
  draftSaved: false,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
  /** Probeable types also say what happened with the ask-first reminder */
  (e: 'submit', probeReminder?: ProbeReminderOutcome): void
}>()

// Only the probeable inputs need the course, so it is not a prop of every input
provide(PROBE_COURSE_ID, computed(() => props.courseId))

// Computed property for v-model binding
const inputValue = computed({
  get: () => props.modelValue,
  set: (value: string) => emit('update:modelValue', value),
})

// Get the appropriate input component for the activity type
const InputComponent = computed(() => {
  if (!isActivityTypeRegistered(props.activityType)) {
    return null
  }
  return getActivityInput(props.activityType)
})
</script>

<style scoped>
.activity-input-fallback {
  padding: var(--spacing-lg);
  text-align: center;
  color: var(--color-text-primary);
}
</style>
