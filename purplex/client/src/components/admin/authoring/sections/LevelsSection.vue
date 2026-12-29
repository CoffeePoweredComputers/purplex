<template>
  <div class="levels">
    <div class="au-bar">
      <label class="au-check">
        <input
          id="levels_enabled"
          type="checkbox"
          data-testid="levels-enabled"
          :checked="levels.isEnabled.value"
          @change="levels.setEnabled(($event.target as HTMLInputElement).checked)"
        >
        <span>{{ t('admin.authoring.levels.enable') }}</span>
      </label>
      <label
        v-if="levels.isEnabled.value"
        class="au-check"
      >
        <span>{{ t('admin.authoring.levels.atMost') }}</span>
        <input
          id="levels_threshold"
          type="number"
          min="1"
          max="10"
          data-testid="levels-threshold"
          :value="levels.threshold.value"
          @change="setThreshold($event.target as HTMLInputElement)"
        >
        <span>{{ t('admin.authoring.levels.segments') }}</span>
      </label>
    </div>
    <p class="au-note">
      {{ t('admin.authoring.levels.about') }}
    </p>

    <div
      v-if="levels.isEnabled.value"
      class="examples"
    >
      <section
        v-for="{ name, short } in EXAMPLES"
        :key="name"
        class="au-box example"
        :data-testid="`levels-${short}`"
        :aria-labelledby="`levels_${name}_title`"
      >
        <h3 :id="`levels_${name}_title`">
          {{ t(`admin.authoring.levels.${short}.title`) }}
        </h3>
        <div>
          <label
            class="au-label"
            :for="`levels_${name}_prompt`"
          >{{ t('admin.authoring.levels.studentWrites') }}</label>
          <textarea
            :id="`levels_${name}_prompt`"
            rows="4"
            :data-testid="`levels-${short}-prompt`"
            :value="levels.config.examples[name].prompt"
            :placeholder="t(`admin.authoring.levels.${short}.placeholder`)"
            @input="edit(name).setPrompt(($event.target as HTMLTextAreaElement).value)"
          />
        </div>
        <div class="segments">
          <span class="au-label">{{ t('admin.authoring.levels.itsSegments') }}</span>
          <div
            v-for="(text, index) in levels.config.examples[name].segments"
            :key="index"
            :class="['au-row', { lit: isLit(name, index) }]"
            :data-testid="`levels-${short}-segment-${index}`"
            @focusin="light(name, index)"
          >
            <div class="segment">
              <input
                :id="`levels_${name}_${index}_text`"
                type="text"
                :aria-label="t('admin.authoring.levels.segmentText', { number: index + 1 })"
                :placeholder="t('admin.authoring.levels.segmentPlaceholder')"
                :value="text"
                :class="{ 'is-missing': authoring.issueAt(`levels_${name}_${index}_text`) }"
                @input="edit(name).setText(index, ($event.target as HTMLInputElement).value)"
              >
              <input
                :id="`levels_${name}_${index}_lines`"
                type="text"
                :aria-label="t('admin.authoring.levels.segmentLines', { number: index + 1 })"
                :placeholder="t('admin.authoring.levels.linesPlaceholder')"
                :value="levels.codeLinesText(name, index)"
                :class="['au-mono', { 'is-wrong': authoring.issueAt(`levels_${name}_${index}_lines`) }]"
                @input="setLines(name, index, ($event.target as HTMLInputElement).value)"
                @blur="levels.settleCodeLinesText(name, index)"
              >
              <button
                type="button"
                class="au-button square"
                :aria-label="t('admin.authoring.levels.removeSegment', { number: index + 1 })"
                @click="removeSegment(name, index)"
              >
                ×
              </button>
            </div>
            <p
              v-if="authoring.issueAt(`levels_${name}_${index}_text`)"
              class="au-message missing"
            >
              {{ authoring.issueAt(`levels_${name}_${index}_text`)?.message }}
            </p>
            <p
              v-if="authoring.issueAt(`levels_${name}_${index}_lines`)"
              class="au-message wrong"
            >
              {{ authoring.issueAt(`levels_${name}_${index}_lines`)?.message }}
            </p>
          </div>
        </div>
        <div>
          <button
            type="button"
            class="au-button small"
            :data-testid="`levels-${short}-add`"
            @click="addSegment(name)"
          >
            {{ t('admin.authoring.levels.addSegment') }}
          </button>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * How explanations are classified by level: how many segments a high-level
 * one may have, and an example of each level with the lines it covers.
 */
import { nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import type { SegmentationExampleName } from '../../../../composables/admin/useSegmentation'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const levels = props.editor.segmentation

const EXAMPLES = [
  { name: 'relational', short: 'high' },
  { name: 'multi_structural', short: 'line' },
] as const

const EDITS = {
  relational: {
    setPrompt: levels.setRelationalPrompt,
    setText: levels.updateRelationalSegmentText,
    add: levels.addRelationalSegment,
    remove: levels.removeRelationalSegment,
  },
  multi_structural: {
    setPrompt: levels.setMultiStructuralPrompt,
    setText: levels.updateMultiStructuralSegmentText,
    add: levels.addMultiStructuralSegment,
    remove: levels.removeMultiStructuralSegment,
  },
}
const edit = (name: SegmentationExampleName) => EDITS[name]

function setThreshold(input: HTMLInputElement) {
  const value = parseInt(input.value, 10)
  if (!Number.isNaN(value)) {
    levels.setThreshold(value)
  }
  input.value = String(levels.threshold.value)
}

// The row whose lines are lit in the function pane
const lit = ref<string | null>(null)
const rowKey = (name: SegmentationExampleName, index: number) => `${name}-${index}`
const isLit = (name: SegmentationExampleName, index: number) =>
  lit.value === rowKey(name, index) && props.authoring.litLines.value.length > 0

function light(name: SegmentationExampleName, index: number) {
  lit.value = rowKey(name, index)
  const lineCount = props.editor.form.form.reference_solution.split('\n').length
  props.authoring.lightLines(
    (levels.config.examples[name].code_lines[index] ?? []).filter(line => line <= lineCount),
  )
}

function setLines(name: SegmentationExampleName, index: number, text: string) {
  levels.setCodeLinesText(name, index, text)
  light(name, index)
}

async function addSegment(name: SegmentationExampleName) {
  edit(name).add()
  await nextTick()
  document.getElementById(`levels_${name}_${levels.config.examples[name].segments.length - 1}_text`)?.focus()
}

function removeSegment(name: SegmentationExampleName, index: number) {
  edit(name).remove(index)
  props.authoring.lightLines([])
}
</script>

<style scoped>
.levels {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
  padding: 4px;
}

.au-bar {
  gap: 18px;
}

.examples {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--spacing-md);
  align-items: start;
}

.example {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
}

.example h3 {
  margin: 0;
  font-size: 0.9375rem;
  font-weight: 700;
  color: var(--color-text-primary);
}

.segment {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 84px 34px;
  gap: 6px;
  align-items: center;
}

@media (width <= 768px) {
  .examples {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
