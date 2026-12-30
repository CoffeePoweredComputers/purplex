<template>
  <div
    class="cells"
    role="group"
    :aria-label="label"
    :style="{ '--cell-columns': columns }"
  >
    <div
      v-for="(parameter, index) in parameters"
      :key="index"
      class="cell"
    >
      <label
        class="au-mono name"
        :for="`${idPrefix}_${index}`"
      >
        <strong>{{ parameter.name }}</strong>
        {{ tests.getTypeLabel(parameter.type) }}
      </label>
      <input
        :id="`${idPrefix}_${index}`"
        type="text"
        spellcheck="false"
        autocomplete="off"
        :data-testid="`${idPrefix.replace(/_/g, '-')}-${index}`"
        :value="call.cells.value[index]"
        :placeholder="tests.getParameterPlaceholder(parameter.type)"
        :class="['au-mono', {
          'is-missing': call.issues.value[index]?.kind === 'missing',
          'is-wrong': call.issues.value[index]?.kind === 'error',
        }]"
        :aria-invalid="call.issues.value[index]?.kind === 'error' ? 'true' : undefined"
        :aria-describedby="call.issues.value[index] ? `${idPrefix}_${index}_message` : undefined"
        @input="call.setCell(index, ($event.target as HTMLInputElement).value)"
        @keydown.enter.prevent="emit('enter')"
      >
      <p
        v-if="call.issues.value[index]"
        :id="`${idPrefix}_${index}_message`"
        :class="['au-message', call.issues.value[index]?.kind === 'error' ? 'wrong' : 'missing']"
      >
        {{ call.issues.value[index]?.message }}
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
/** A value per parameter of the signature: one call of the author's function. */
import { computed } from 'vue'
import type { UseArgValuesReturn } from '../../../../composables/admin/useArgValues'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import { weightOf } from './columnWeight'

const props = defineProps<{
  editor: UseProblemEditorReturn
  call: UseArgValuesReturn
  /** What the call is for */
  label: string
  /** The cells have the ids `<prefix>_0`, `<prefix>_1`, ... */
  idPrefix: string
}>()
const emit = defineEmits<{ enter: [] }>()

const tests = props.editor.testCases
const parameters = computed(() => props.editor.signature.functionParameters.value)
const columns = computed(() => parameters.value
  .map(({ type }) => `minmax(64px, ${weightOf(type)}fr)`)
  .join(' ') || 'none')
</script>

<style scoped>
.cells {
  --cell-columns: none;

  display: grid;
  grid-template-columns: var(--cell-columns);
  gap: 6px;
  min-width: 0;

  /* Room for the focus ring of the cells */
  padding: 3px;
  margin: -3px;
  overflow-x: auto;
}

.cell {
  min-width: 0;
}

.name {
  display: block;
  margin: 0 0 2px;
  overflow: hidden;
  font-weight: 500;
  color: var(--color-text-primary);
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
