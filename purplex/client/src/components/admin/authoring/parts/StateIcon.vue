<template>
  <svg
    :width="size"
    :height="size"
    :class="['state-icon', state]"
    viewBox="0 0 24 24"
    aria-hidden="true"
  >
    <path
      class="shape"
      :d="SHAPES[state].shape"
    />
    <path
      class="mark"
      :d="SHAPES[state].mark"
    />
  </svg>
</template>

<script setup lang="ts">
/** How far a step is, as a shape and a color. The words are beside it. */
import type { StepState } from '../../../../composables/admin/useAuthoringState'

withDefaults(defineProps<{
  /** How far it is; 'view' for something to look at, an eye */
  state: StepState | 'view'
  size?: number
}>(), { size: 20 })

const CIRCLE = 'M12 3 a9 9 0 0 1 0 18 a9 9 0 0 1 0 -18 z'

const SHAPES: Record<StepState | 'view', { shape: string; mark: string }> = {
  empty: { shape: CIRCLE, mark: '' },
  todo: { shape: CIRCLE, mark: 'M12 3 a9 9 0 0 1 0 18 z' },
  ok: { shape: CIRCLE, mark: 'M7.5 12.4 l3 3 l6 -6.8' },
  stale: { shape: 'M12 2.5 L22 20.5 L2 20.5 z', mark: 'M12 9.5 v5 M12 18 v0.2' },
  view: { shape: 'M2 12 q10 -12 20 0 q-10 12 -20 0 z', mark: 'M12 9 a3 3 0 0 1 0 6 a3 3 0 0 1 0 -6 z' },
  error: { shape: 'M3 3 h18 v18 h-18 z', mark: 'M12 7 v6 M12 17 v0.2' },
}
</script>

<style scoped>
.state-icon {
  flex: none;
}

.shape,
.mark {
  fill: none;
  stroke-width: 2.4;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.empty .shape {
  stroke: var(--color-text-primary);
  stroke-dasharray: 3.5 4;
}

.todo .shape {
  stroke: var(--color-warning);
}

.todo .mark {
  fill: var(--color-warning);
}

.ok .shape {
  fill: var(--color-success);
  stroke: var(--color-success);
}

.stale .shape {
  fill: var(--color-warning);
  stroke: var(--color-warning);
}

.error .shape {
  fill: var(--color-error);
  stroke: var(--color-error);
}

.view .shape {
  stroke: var(--color-accent);
}

.view .mark {
  fill: var(--color-accent);
}

.ok .mark,
.stale .mark,
.error .mark {
  stroke: var(--color-bg-panel);
}
</style>
