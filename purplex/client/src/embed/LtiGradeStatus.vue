<template>
  <p
    v-if="grade && grade.state !== 'none'"
    class="embed-grade"
    :class="{ 'is-warning': grade.state === 'failed' }"
    role="status"
    aria-live="polite"
  >
    {{ $t(`embed.lti.grade.${grade.state}`, { score: grade.score ?? 0 }) }}
  </p>
</template>

<script setup lang="ts">
/** One line in an LTI embed that says whether the course site has the grade. */
import { watch } from 'vue'
import type { LtiGrade } from './embedSession'
import { useLtiGrade } from './useLtiGrade'

const props = defineProps<{
  fetchGrade: () => Promise<LtiGrade>
  /** Submissions graded on this page: another one may change the grade. */
  graded: number
}>()

const { grade, refresh } = useLtiGrade(props.fetchGrade)
watch(() => props.graded, refresh, { immediate: true })
</script>

<style scoped>
.embed-grade {
  margin: 0;
  padding: var(--spacing-sm) var(--spacing-lg);
  background: var(--color-bg-panel);
  color: var(--color-text-primary);
  border: 1px solid transparent;
  border-radius: var(--radius-base);
}

.embed-grade.is-warning {
  background: var(--color-warning-bg);
  color: var(--color-warning-text);
  border-color: var(--color-warning-border);
}
</style>
