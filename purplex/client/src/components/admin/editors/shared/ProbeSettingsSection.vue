<template>
  <div class="form-section rounded-lg border-default">
    <h3>{{ $t('admin.editors.probeSettings.title') }}</h3>
    <p class="section-description">
      {{ $t('admin.editors.probeSettings.sectionDescription') }}
    </p>

    <!-- Probe Mode Selection - Segmented Control -->
    <div class="probe-mode-section">
      <div class="probe-mode-header">
        <span class="probe-mode-label">{{ $t('admin.editors.probeSettings.probeMode') }}</span>
      </div>

      <div class="segmented-control">
        <button
          v-for="(mode, index) in PROBE_MODES"
          :key="mode.value"
          :class="[
            'segment',
            { 'selected': config.probeMode.value === mode.value },
            { 'first': index === 0 },
            { 'last': index === PROBE_MODES.length - 1 }
          ]"
          type="button"
          :aria-pressed="config.probeMode.value === mode.value"
          @click="config.setProbeMode(mode.value)"
        >
          {{ $t(mode.labelKey) }}
        </button>
      </div>

      <p class="mode-description-text">
        {{ selectedModeDescription }}
      </p>
    </div>

    <!-- Probe Limits - Horizontal Row -->
    <div
      v-if="config.showMaxProbesField.value"
      class="probe-limits-section"
    >
      <div class="probe-limits-header">
        <span class="probe-limits-label">{{ $t('admin.editors.probeSettings.probeLimits') }}</span>
      </div>

      <div class="limits-row">
        <div class="limit-field">
          <label for="max_probes">{{ $t('admin.editors.probeSettings.budget') }}</label>
          <input
            id="max_probes"
            :value="config.maxProbes.value"
            type="number"
            min="1"
            max="100"
            required
            @input="config.setMaxProbes(parseInt(($event.target as HTMLInputElement).value) || 10)"
          >
        </div>

        <div
          v-if="config.showRefillSecondsField.value"
          class="limit-field"
        >
          <label for="refill_seconds">{{ $t('admin.editors.probeSettings.refillSeconds') }}</label>
          <input
            id="refill_seconds"
            :value="config.refillSeconds.value"
            type="number"
            :min="REFILL_SECONDS_MIN"
            :max="REFILL_SECONDS_MAX"
            required
            @input="config.setRefillSeconds(Number(($event.target as HTMLInputElement).value))"
          >
        </div>

        <template v-if="config.showCooldownFields.value">
          <div class="limit-field">
            <label for="cooldown_attempts">{{ $t('admin.editors.probeSettings.submissionsToRefill') }}</label>
            <input
              id="cooldown_attempts"
              :value="config.cooldownAttempts.value"
              type="number"
              min="1"
              max="10"
              required
              @input="config.setCooldownAttempts(parseInt(($event.target as HTMLInputElement).value) || 3)"
            >
          </div>

          <div class="limit-field">
            <label for="cooldown_refill">{{ $t('admin.editors.probeSettings.probesPerRefill') }}</label>
            <input
              id="cooldown_refill"
              :value="config.cooldownRefill.value"
              type="number"
              min="1"
              max="20"
              required
              @input="config.setCooldownRefill(parseInt(($event.target as HTMLInputElement).value) || 5)"
            >
          </div>
        </template>
      </div>
    </div>

    <div class="default-probe-setting">
      <label for="default_probe">{{ $t('admin.editors.probeSettings.defaultProbe') }}</label>
      <div class="default-probe-call">
        <span>{{ config.functionName.value }}(</span>
        <input
          id="default_probe"
          :value="config.defaultProbeText.value"
          type="text"
          autocomplete="off"
          spellcheck="false"
          aria-describedby="default-probe-hint"
          :aria-invalid="config.defaultProbeError.value ? 'true' : undefined"
          @input="config.setDefaultProbeText(($event.target as HTMLInputElement).value)"
        >
        <span>)</span>
      </div>
      <p v-if="config.keepsSavedDefault.value">
        {{ $t('admin.editors.probeSettings.defaultProbeKept') }}
      </p>
      <p id="default-probe-hint">
        {{ $t('admin.editors.probeSettings.defaultProbeHint') }}
      </p>
    </div>

    <div class="reminder-setting">
      <label for="probe_first_reminder">
        <input
          id="probe_first_reminder"
          type="checkbox"
          :checked="config.probeFirstReminder.value"
          aria-describedby="probe-first-reminder-hint"
          @change="config.setProbeFirstReminder(($event.target as HTMLInputElement).checked)"
        >
        {{ $t('admin.editors.probeSettings.reminder') }}
      </label>
      <p id="probe-first-reminder-hint">
        {{ $t('admin.editors.probeSettings.reminderHint') }}
      </p>
    </div>

    <!-- Validation Warning -->
    <div
      v-if="config.validationError.value"
      class="validation-warning"
    >
      <span class="warning-icon">!</span>
      {{ config.validationError.value }}
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  PROBE_MODES,
  REFILL_SECONDS_MAX,
  REFILL_SECONDS_MIN,
  type UseProbeConfigReturn,
} from '@/composables/admin/useProbeConfig';

const { t } = useI18n();

interface Props {
  /** Probe configuration composable */
  config: UseProbeConfigReturn;
}

const props = defineProps<Props>();

// Get description for currently selected mode
const selectedModeDescription = computed(() => {
  const selected = PROBE_MODES.find(m => m.value === props.config.probeMode.value);
  return selected ? t(selected.descriptionKey) : '';
});
</script>

<style scoped>
/* Common Utilities */
.rounded-lg {
  border-radius: var(--radius-lg);
}

.border-default {
  border: 2px solid var(--color-border);
}

/* Form Section */
.form-section {
  background: var(--color-bg-panel);
  padding: var(--spacing-xl);
  box-shadow: var(--shadow-base);
}

.form-section h3 {
  margin: 0 0 var(--spacing-md) 0;
  color: var(--color-text-primary);
  font-size: var(--font-size-lg);
  font-weight: 600;
  padding-bottom: var(--spacing-base);
  border-bottom: 2px solid var(--color-border);
}

.section-description {
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
  margin-bottom: var(--spacing-lg);
}

/* Probe Mode Section */
.probe-mode-section {
  margin-bottom: var(--spacing-lg);
}

.probe-mode-header {
  margin-bottom: var(--spacing-sm);
}

.probe-mode-label {
  font-weight: 500;
  color: var(--color-text-secondary);
  font-size: var(--font-size-sm);
}

/* Segmented Control */
.segmented-control {
  display: flex;
  background: var(--color-bg-hover);
  border: 2px solid var(--color-border);
  border-radius: var(--radius-base);
  padding: 2px;
  gap: 2px;
}

.segment {
  flex: 1;
  padding: var(--spacing-sm) var(--spacing-md);
  background: transparent;
  border: none;
  color: var(--color-text-secondary);
  font-size: var(--font-size-sm);
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s ease;
  border-radius: calc(var(--radius-base) - 4px);
}

.segment:hover:not(.selected) {
  background: var(--color-bg-panel);
  color: var(--color-text-primary);
}

.segment.selected {
  background: var(--color-accent);
  color: var(--color-text-on-filled);
}

.mode-description-text {
  margin: var(--spacing-sm) 0 0 0;
  color: var(--color-text-primary);
  font-size: var(--font-size-xs);
}

/* Probe Limits Section */
.probe-limits-section {
  padding: var(--spacing-md);
  background: var(--color-bg-hover);
  border-radius: var(--radius-base);
}

.probe-limits-header {
  margin-bottom: var(--spacing-sm);
}

.probe-limits-label {
  font-weight: 500;
  color: var(--color-text-secondary);
  font-size: var(--font-size-sm);
}

.limits-row {
  display: flex;
  gap: var(--spacing-lg);
  flex-wrap: wrap;
}

.limit-field {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs);
}

.limit-field label {
  color: var(--color-text-primary);
  font-size: var(--font-size-xs);
  font-weight: 500;
}

.limit-field input[type="number"] {
  width: 80px;
}

.default-probe-call input {
  flex: 1;
  min-width: 0;
}

.limit-field input[type="number"],
.default-probe-call input {
  padding: var(--spacing-sm);
  background: var(--color-bg-input);
  border: 2px solid var(--color-border);
  border-radius: var(--radius-base);
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
  font-family: inherit;
  transition: var(--transition-base);
}

.limit-field input:focus,
.default-probe-call input:focus {
  outline: none;
  border-color: var(--color-focus-ring);
  background: var(--color-bg-panel);
}

.default-probe-setting {
  margin-top: var(--spacing-lg);
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
  text-align: left;
}

.default-probe-setting label {
  font-weight: 500;
}

.default-probe-setting p {
  margin: var(--spacing-xs) 0 0;
}

.default-probe-call {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  margin-top: var(--spacing-xs);
  font-family: monospace;
}

.reminder-setting {
  margin-top: var(--spacing-lg);
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
  text-align: left;
}

.reminder-setting label {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
  font-weight: 500;
}

.reminder-setting p {
  margin: var(--spacing-xs) 0 0;
}

/* Validation Warning */
.validation-warning {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
  margin-top: var(--spacing-md);
  padding: var(--spacing-sm) var(--spacing-md);
  background: var(--color-warning-overlay);
  border: 1px solid var(--color-warning-accent);
  border-radius: var(--radius-base);
  color: var(--color-warning);
  font-size: var(--font-size-sm);
}

.warning-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  background: var(--color-warning);
  color: var(--color-text-on-filled);
  border-radius: 50%;
  font-weight: bold;
  font-size: var(--font-size-xs);
  flex-shrink: 0;
}
</style>
