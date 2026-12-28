<template>
  <div
    :class="['needs', { stale: staleNeeds.length > 0 }]"
    data-testid="authoring-needs"
  >
    <span class="lead">{{ lead }}</span>
    <button
      v-for="need in authoring.activeStep.value?.needs ?? []"
      :key="need"
      type="button"
      class="need"
      @click="authoring.openNeed(need)"
    >
      <StateIcon
        :state="authoring.stateOfNeed(need)"
        :size="14"
      />
      {{ t(`admin.authoring.sections.${need}`) }}
    </button>
    <button
      v-if="staleNeeds.length > 0"
      type="button"
      class="au-button small au-push"
      data-testid="authoring-still-right"
      @click="authoring.confirmStillRight"
    >
      {{ t('admin.authoring.needs.stillRight') }}
    </button>
  </div>
</template>

<script setup lang="ts">
/** What the open tab builds on, and whether that changed since it was filled in. */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../composables/admin/useAuthoringState'
import StateIcon from './parts/StateIcon.vue'

const props = defineProps<{ authoring: UseAuthoringStateReturn }>()
const { t } = useI18n()

const staleNeeds = computed(() => props.authoring.staleNeeds.value)

const lead = computed(() => {
  if (staleNeeds.value.length > 0) {
    return t('admin.authoring.needs.changed', {
      part: staleNeeds.value.map(need => t(`admin.authoring.sections.${need}`)).join(', '),
    })
  }
  return t(`admin.authoring.needs.${props.authoring.activeStep.value?.needs.length ? 'buildsOn' : 'nothing'}`)
})
</script>

<style scoped>
.needs {
  display: flex;
  flex: none;
  gap: var(--spacing-sm);
  align-items: center;
  height: 32px;
  padding: 0 var(--spacing-sm);
  margin: 0 0 var(--spacing-sm);
  font-size: 0.8125rem;
  border-radius: 0 0 var(--radius-base) var(--radius-base);
}

.needs.stale {
  color: var(--color-warning-text);
  background: var(--color-warning-bg);
}

.lead {
  overflow: hidden;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.need {
  display: flex;
  gap: 5px;
  align-items: center;
  padding: 2px 4px;
  font: inherit;
  font-weight: 600;
  color: var(--color-text-primary);
  text-decoration: underline;
  white-space: nowrap;
  cursor: pointer;
  background: none;
  border: 0;
}
</style>
