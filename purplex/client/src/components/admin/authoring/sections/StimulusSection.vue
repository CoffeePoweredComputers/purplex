<template>
  <div class="stimulus">
    <div class="au-bar">
      <label
        class="au-label mode-label"
        for="display_mode"
      >{{ t('admin.authoring.fields.display_mode') }}</label>
      <select
        id="display_mode"
        class="mode"
        data-testid="stimulus-mode"
        :value="mode"
        @change="config.setDisplayMode(($event.target as HTMLSelectElement).value as DisplayMode)"
      >
        <option
          v-for="known in DISPLAY_MODES"
          :key="known"
          :value="known"
        >
          {{ t(`admin.authoring.stimulus.modes.${known}`) }}
        </option>
      </select>
    </div>
    <p
      v-for="message in messages"
      :key="message"
      class="au-banner wrong"
      role="alert"
      data-testid="stimulus-error"
    >
      {{ message }}
    </p>

    <StimulusCalls
      v-if="mode === 'function_table'"
      :editor="editor"
      :authoring="authoring"
    />

    <template v-else-if="mode === 'terminal'">
      <div class="runs">
        <div
          v-for="(run, r) in config.runs.value"
          :key="r"
          class="au-box run"
          :data-testid="`run-${r}`"
        >
          <div class="au-bar">
            <strong>{{ run.label || t('admin.authoring.stimulus.run', { number: r + 1 }) }}</strong>
            <button
              :id="`run_${r}_add`"
              type="button"
              class="au-button small"
              :data-testid="`run-${r}-add`"
              @click="addLine(r)"
            >
              {{ t('admin.authoring.stimulus.addLine') }}
            </button>
            <button
              type="button"
              class="au-button small au-push"
              :data-testid="`run-${r}-remove`"
              :aria-label="t('admin.authoring.stimulus.removeRunNumber', { number: r + 1 })"
              @click="config.removeRun(r)"
            >
              {{ t('admin.authoring.stimulus.removeRun') }}
            </button>
          </div>
          <div
            v-for="(line, l) in run.interactions"
            :key="l"
            class="line"
          >
            <select
              :value="line.type"
              :data-testid="`run-${r}-line-${l}-type`"
              :aria-label="`${lineLabel(r, l)}: ${t('admin.authoring.stimulus.kind')}`"
              @change="config.updateLine(r, l, { type: ($event.target as HTMLSelectElement).value as 'input' | 'output' })"
            >
              <option value="output">
                {{ t('admin.authoring.stimulus.output') }}
              </option>
              <option value="input">
                {{ t('admin.authoring.stimulus.input') }}
              </option>
            </select>
            <input
              :id="`run_${r}_line_${l}`"
              type="text"
              spellcheck="false"
              autocomplete="off"
              :data-testid="`run-${r}-line-${l}-text`"
              :aria-label="lineLabel(r, l)"
              :value="line.text"
              :class="['au-mono', { 'is-missing': authoring.issueAt(`run_${r}_line_${l}`) }]"
              @input="config.updateLine(r, l, { text: ($event.target as HTMLInputElement).value })"
            >
            <button
              type="button"
              class="au-button square"
              :data-testid="`run-${r}-line-${l}-remove`"
              :aria-label="t('admin.authoring.stimulus.removeLine', { run: r + 1, line: l + 1 })"
              @click="config.removeLine(r, l)"
            >
              ×
            </button>
          </div>
        </div>
        <div>
          <button
            id="run_add"
            type="button"
            class="au-button small"
            data-testid="run-add"
            @click="config.addRun"
          >
            {{ t('admin.authoring.stimulus.addRun') }}
          </button>
        </div>
      </div>
      <div class="preview">
        <span class="au-label">{{ t('admin.authoring.stimulus.preview') }}</span>
        <TerminalDisplay
          class="terminal"
          data-testid="stimulus-preview"
          :runs="config.runs.value"
        />
      </div>
    </template>

    <template v-else>
      <div>
        <label
          class="au-label"
          for="image_url"
        >{{ t('admin.authoring.fields.image_url') }}</label>
        <input
          id="image_url"
          type="text"
          inputmode="url"
          spellcheck="false"
          autocomplete="off"
          data-testid="authoring-field-image_url"
          placeholder="https://"
          :value="config.imageUrl.value"
          :class="{
            'is-missing': imageIssue?.kind === 'missing',
            'is-wrong': imageIssue?.kind === 'error',
          }"
          @input="config.setImageUrl(($event.target as HTMLInputElement).value)"
        >
        <p
          v-if="imageIssue?.kind === 'error'"
          class="au-message wrong"
        >
          {{ imageIssue.message }}
        </p>
      </div>
      <div>
        <label
          class="au-label"
          for="image_alt_text"
        >{{ t('admin.authoring.fields.image_alt_text') }}</label>
        <input
          id="image_alt_text"
          type="text"
          data-testid="authoring-field-image_alt_text"
          :placeholder="t('admin.authoring.stimulus.altPlaceholder')"
          :value="config.altText.value"
          @input="config.setAltText(($event.target as HTMLInputElement).value)"
        >
      </div>
      <div
        class="image"
        data-testid="stimulus-preview"
      >
        <!-- Kept while it does not load: a later address may -->
        <img
          v-if="imageAddress"
          v-show="failedAddress !== imageAddress"
          :src="imageAddress"
          :alt="config.altText.value || t('admin.authoring.stimulus.imageAlt')"
          @error="failedAddress = imageAddress"
        >
        <p v-if="!imageAddress">
          {{ t('admin.authoring.stimulus.noImage') }}
        </p>
        <p
          v-else-if="failedAddress === imageAddress"
          role="status"
        >
          {{ t('admin.authoring.stimulus.imageFailed') }}
        </p>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
/** What students of a Prompt problem are shown, and how it looks to them. */
import { computed, nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import { DISPLAY_MODES, type DisplayMode } from '../../../../composables/admin/usePromptConfig'
import TerminalDisplay from '../../../ui/TerminalDisplay.vue'
import StimulusCalls from '../parts/StimulusCalls.vue'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const config = props.editor.promptConfig
const mode = computed(() => config.displayMode.value)

/** The server's messages about any of the fields: they name what they are about. */
const messages = computed(() => {
  const errors = props.editor.serverErrors.value
  return ['display_mode', 'display_data', 'image_url', 'image_alt_text']
    .flatMap(field => errors[field] ?? [])
})

// ===== RUNS =====

function lineLabel(run: number, line: number): string {
  return t('admin.authoring.stimulus.line', { run: run + 1, line: line + 1 })
}

async function addLine(run: number) {
  config.addLine(run)
  await nextTick()
  document.getElementById(`run_${run}_line_${config.runs.value[run].interactions.length - 1}`)?.focus()
}

// ===== IMAGE =====

const imageIssue = computed(() => props.authoring.issueAt('image_url'))
const imageAddress = computed(() =>
  config.isValidUrl.value ? config.imageUrl.value.trim() : '')
const failedAddress = ref('')
</script>

<style scoped>
.stimulus {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  padding: 4px;
}

.authoring .mode-label {
  margin: 0;
}

.authoring .mode {
  width: 220px;
}

.runs {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  overflow-y: auto;
}

.run {
  display: flex;
  flex: none;
  flex-direction: column;
  gap: 5px;
}

.line {
  display: grid;
  grid-template-columns: 146px minmax(0, 1fr) 36px;
  gap: 6px;
}

.preview {
  flex: none;
}

.terminal {
  height: 150px;
  overflow-y: auto;
}

.image {
  display: flex;
  flex: 1;
  align-items: center;
  justify-content: center;
  min-height: 120px;
  overflow: hidden;
  font-weight: 600;
  border: 2px dashed var(--color-border);
  border-radius: var(--radius-lg);
}

.image img {
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
}

.image p {
  margin: 0;
}
</style>
