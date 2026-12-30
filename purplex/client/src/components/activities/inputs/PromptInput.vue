<template>
  <DescriptionInput
    v-model="inputValue"
    :problem="problem"
    :disabled="disabled"
    :draft-saved="draftSaved"
    :section-label="sectionLabel"
    @submit="$emit('submit')"
  />
</template>

<script setup lang="ts">
/**
 * PromptInput - Input component for Prompt (image-based EiPL) activities.
 *
 * Thin wrapper around DescriptionInput with Prompt-specific label.
 * What the student looks at (an image, a terminal session or a table of
 * function calls) is displayed by ProblemSet.vue, not here.
 */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import DescriptionInput from './DescriptionInput.vue'
import type { ActivityProblem } from '../types'

interface Props {
  /** User's input text (v-model) */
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

const { t } = useI18n()

/** Heading of the answer box, by what the student looks at. */
const sectionLabel = computed(() => {
  const display = props.problem?.display_config
  if (display?.show_terminal) {return t('problems.prompt.sectionLabelTerminal')}
  if (display?.show_function_table) {return t('problems.prompt.sectionLabelFunctionTable')}
  return t('problems.prompt.sectionLabel')
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
  (e: 'submit'): void
}>()

// Computed value for v-model binding
const inputValue = computed({
  get: () => props.modelValue,
  set: (value: string) => emit('update:modelValue', value),
})
</script>
