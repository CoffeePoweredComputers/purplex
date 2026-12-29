<template>
  <nav
    class="tabs"
    :aria-label="t('admin.authoring.tabs.label')"
  >
    <button
      v-for="step in authoring.steps.value"
      :key="step.name"
      type="button"
      :class="['tab', { open: step.name === current, pin: step.name === 'function' }]"
      :aria-current="step.name === current ? 'step' : undefined"
      :data-testid="`authoring-tab-${step.name}`"
      :data-state="step.state"
      :title="step.status"
      @click="authoring.openStep(step.name)"
    >
      <StateIcon :state="step.state" />
      <span class="words">
        <span class="name">
          {{ step.number }}
          <span
            v-if="step.name === 'function'"
            aria-hidden="true"
          >◂</span>
          {{ t(`admin.authoring.sections.${step.name}`) }}
        </span>
        <span :class="['status', step.state]">{{ step.status }}</span>
      </span>
    </button>
  </nav>
</template>

<script setup lang="ts">
/** The steps in the order they build on each other; the function is in the pane. */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../composables/admin/useAuthoringState'
import StateIcon from './parts/StateIcon.vue'

const props = defineProps<{ authoring: UseAuthoringStateReturn }>()
const { t } = useI18n()

/** Where the author is: the open tab, or the pane after going there. */
const current = computed(() =>
  props.authoring.pane.isCurrent.value ? 'function' : props.authoring.activeTab.value)
</script>

<style scoped>
.tabs {
  display: flex;
  flex: none;
  gap: 2px;
  height: 54px;
  border-bottom: 2px solid var(--color-border);
}

.tab {
  display: flex;
  flex: 0 1 210px;
  gap: var(--spacing-sm);
  align-items: center;
  min-width: 0;
  padding: 4px 8px;
  font: inherit;
  color: var(--color-text-primary);
  cursor: pointer;
  background: none;
  border: 0;
  border-bottom: 3px solid transparent;
  border-radius: 0;
}

.tab:hover {
  background: var(--color-bg-hover);
}

.tab.pin {
  border-right: 2px solid var(--color-border);
  border-left: 2px solid var(--color-border);
}

.tab.open {
  background: var(--color-info-bg);
  border-bottom-color: var(--color-accent);
}

.words {
  display: flex;
  flex-direction: column;
  min-width: 0;
  text-align: left;
}

.name,
.status {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.name {
  font-weight: 700;
}

.status {
  font-size: var(--font-size-xs);
  font-weight: 600;
}

.status.ok {
  color: var(--color-success-text);
}

.status.todo,
.status.stale {
  color: var(--color-warning-text);
}

.status.error {
  color: var(--color-error-text);
}

@media (width <= 1024px) {
  .tabs {
    height: auto;
    overflow-x: auto;
  }

  .tab {
    flex: 1 0 150px;
  }
}
</style>
