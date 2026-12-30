<template>
  <div
    :id="id"
    ref="root"
    :class="['code-box', { 'is-missing-code': state === 'missing', 'is-wrong-code': state === 'error' }]"
    :style="{ '--code-font-size': `${fontSize}px` }"
  >
    <Editor
      :language="language"
      :value="modelValue"
      :placeholder="placeholder"
      :markers="markers"
      :tab-target-id="tabTargetId"
      height="100%"
      width="100%"
      @update:value="emit('update:modelValue', $event)"
    />
  </div>
</template>

<script setup lang="ts">
/** The code editor filling the space it is given, with some lines marked. */
import { computed, onMounted, ref, watch } from 'vue'
import Editor from '../../../../features/editor/Editor.vue'

const props = withDefaults(defineProps<{
  id: string
  /** What the code is, for screen readers */
  label: string
  modelValue: string
  language: string
  fontSize: number
  placeholder?: string
  /** Lines to mark, from 1 */
  lines?: number[]
  /** Why they are marked: a focused row is about them, or they differ */
  lineKind?: 'lit' | 'differs'
  /** Whether the code is missing or wrong */
  state?: 'missing' | 'error' | null
  /** Where Escape puts the focus */
  tabTargetId?: string | null
}>(), {
  placeholder: '',
  lines: () => [],
  lineKind: 'lit',
  state: null,
  tabTargetId: null,
})

const emit = defineEmits<{ 'update:modelValue': [code: string] }>()

const root = ref<HTMLElement | null>(null)

const markers = computed(() => props.lines.map(line => ({
  row: line - 1,
  className: props.lineKind === 'lit' ? 'code-line-lit' : 'code-line-differs',
})))

function nameInput() {
  root.value?.querySelector('.ace_text-input')?.setAttribute('aria-label', props.label)
}

onMounted(nameInput)
watch(() => props.label, nameInput)
</script>

<style scoped>
.code-box {
  --code-font-size: 14px;

  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}

.code-box :deep(.ace_editor) {
  flex: 1 1 0;
  min-height: 0;
  font-size: var(--code-font-size);
  background: var(--color-bg-input);
  border: 2px solid var(--color-border);
  box-shadow: none;
}

.code-box :deep(.editor-escape-hint) {
  flex: none;
}

.is-missing-code :deep(.ace_editor) {
  border-color: var(--color-warning);
  border-style: dashed;
}

.is-wrong-code :deep(.ace_editor) {
  border-color: var(--color-error);
}

.code-box :deep(.code-line-lit) {
  position: absolute;
  background: var(--color-info-bg);
  border-left: 4px solid var(--color-accent);
}

.code-box :deep(.code-line-differs) {
  position: absolute;
  background: var(--color-warning-overlay);
  border-left: 4px solid var(--color-warning);
}
</style>
