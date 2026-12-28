<template>
  <div class="probes">
    <div>
      <span
        id="probe_mode_label"
        class="au-label"
      >{{ t('admin.authoring.fields.probe_mode') }}</span>
      <div
        class="modes"
        role="group"
        aria-labelledby="probe_mode_label"
        data-testid="authoring-field-probe_mode"
      >
        <button
          v-for="(mode, index) in PROBE_MODES"
          :id="index === 0 ? 'probe_mode' : undefined"
          :key="mode"
          type="button"
          :class="['mode', { chosen: config.probeMode.value === mode }]"
          :data-testid="`probe-mode-${mode}`"
          :aria-pressed="config.probeMode.value === mode"
          @click="config.setProbeMode(mode)"
        >
          {{ t(`admin.authoring.probes.modes.${mode}.label`) }}
        </button>
      </div>
      <p class="au-note">
        {{ t(`admin.authoring.probes.modes.${config.probeMode.value}.description`) }}
        {{ t('admin.authoring.probes.neverStops') }}
      </p>
      <p
        v-for="message in serverErrors.probe_mode"
        :key="message"
        class="au-message wrong"
        role="alert"
      >
        {{ message }}
      </p>
    </div>

    <div
      v-if="config.limits.value.length > 0"
      class="limits"
    >
      <div
        v-for="{ field, value, error } in config.limits.value"
        :key="field"
      >
        <label
          class="au-label"
          :for="field"
        >{{ t(`admin.authoring.fields.${field}`) }}</label>
        <input
          :id="field"
          type="number"
          step="1"
          :data-testid="`authoring-field-${field}`"
          :value="Number.isNaN(value) ? '' : value"
          :class="{ 'is-wrong': error }"
          :aria-invalid="error ? 'true' : undefined"
          :aria-describedby="error ? `${field}_message` : undefined"
          @input="setLimit(field, $event.target as HTMLInputElement)"
        >
        <p
          v-if="error"
          :id="`${field}_message`"
          class="au-message wrong"
        >
          {{ error }}
        </p>
        <p
          v-for="message in serverErrors[field]"
          :key="message"
          class="au-message wrong"
          role="alert"
        >
          {{ message }}
        </p>
      </div>
    </div>

    <div>
      <label class="au-check">
        <input
          id="probe_first_reminder"
          type="checkbox"
          data-testid="authoring-field-probe_first_reminder"
          :checked="config.probeFirstReminder.value"
          aria-describedby="probe_first_reminder_note"
          @change="config.setProbeFirstReminder(($event.target as HTMLInputElement).checked)"
        >
        <span>{{ t('admin.authoring.fields.probe_first_reminder') }}</span>
      </label>
      <p
        id="probe_first_reminder_note"
        class="au-note"
      >
        {{ t('admin.authoring.probes.reminderNote') }}
      </p>
    </div>

    <div data-testid="authoring-field-default_probe">
      <span class="au-label">{{ t('admin.authoring.fields.default_probe') }}</span>
      <ArgCells
        class="first-question"
        :editor="editor"
        :call="first"
        :label="t('admin.authoring.fields.default_probe')"
        id-prefix="default_probe"
      />
      <p
        class="au-note"
        data-testid="default-probe-note"
      >
        {{ firstNote }}
      </p>
      <p class="au-note">
        {{ t('admin.authoring.probes.firstAdvice') }}
      </p>
      <p
        v-for="message in serverErrors.default_probe"
        :key="message"
        class="au-message wrong"
        role="alert"
      >
        {{ message }}
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
/** How many questions students can ask, and the one their box starts with. */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { probeConfigOf } from '../../../../composables/admin/authoringRules'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import { PROBE_MODES, type ProbeLimit } from '../../../../composables/admin/useProbeConfig'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import { callForDisplay } from '../../../../utils/signatureForm'
import ArgCells from '../parts/ArgCells.vue'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const config = computed(() => probeConfigOf(props.editor))
const first = computed(() => config.value.defaultQuestion)
const serverErrors = computed(() => props.editor.serverErrors.value)

function setLimit(field: ProbeLimit, input: HTMLInputElement) {
  config.value.setLimit(field, input.valueAsNumber)
}

const callText = (values: Record<string, unknown>): string => callForDisplay(
  values, props.editor.form.form.function_signature, props.editor.languageKey.value,
)

/** The arguments of the test the box starts with when no question is set. */
const exampleTest = computed((): Record<string, unknown> | null => {
  const { signature, testCases } = props.editor
  const parameters = signature.functionParameters.value
  const index = testCases.testCases.value.findIndex(row => row.is_sample && !row.is_hidden)
  if (index === -1 || parameters.some((_, i) =>
    !testCases.getParameterDisplayValue(testCases.testCases.value[index], i).trim())) {
    return null
  }
  const { inputs } = testCases.convertForBackend(parameters, signature.returnType.value)[index]
  return Object.fromEntries(parameters.map(({ name }, i) => [name, inputs[i]]))
})

const firstNote = computed(() => {
  if (first.value.isUnshown.value) {
    return t('admin.authoring.probes.firstKept')
  }
  if (first.value.value.value) {
    return t('admin.authoring.probes.firstIs', { call: callText(first.value.value.value) })
  }
  if (!first.value.isBlank.value) {
    return t('admin.authoring.probes.firstIncomplete')
  }
  return exampleTest.value
    ? t('admin.authoring.probes.firstFromTest', { call: callText(exampleTest.value) })
    : t('admin.authoring.probes.firstNone')
})
</script>

<style scoped>
.probes {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 4px;
}

.modes {
  display: flex;
}

.mode {
  flex: 1;
  padding: 7px 10px;
  font: inherit;
  font-weight: 600;
  color: var(--color-text-primary);
  cursor: pointer;
  background: var(--color-bg-panel);
  border: 2px solid var(--color-border);
}

.mode + .mode {
  border-left: 0;
}

.mode:first-child {
  border-radius: var(--radius-base) 0 0 var(--radius-base);
}

.mode:last-child {
  border-radius: 0 var(--radius-base) var(--radius-base) 0;
}

.mode.chosen {
  color: var(--color-text-on-filled);
  background: var(--color-accent);
}

.limits {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: flex-start;
}

.limits > div {
  flex: 0 1 200px;
}

.first-question {
  max-width: 760px;
}
</style>
