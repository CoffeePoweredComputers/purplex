<template>
  <p
    v-if="hiddenTests"
    class="hidden-tests-line"
  >
    {{ hiddenTestsText(hiddenTests, $t) }}
  </p>
</template>

<script setup lang="ts">
/**
 * HiddenTestsLine - "3 of 5 hidden tests passed".
 *
 * The server sends students these counts instead of the hidden tests' rows
 * (backend handlers/student_tests.py), and null when there is nothing to
 * count: no hidden tests, or staff, who get every row.
 */
import type { HiddenTests } from '../types'
import { hiddenTestsText } from './feedbackTests'

defineProps<{ hiddenTests?: HiddenTests | null }>()
</script>

<style scoped>
.hidden-tests-line {
  margin: 0;
  padding: var(--spacing-sm) var(--spacing-md);
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
  font-weight: 600;
  text-align: left;
}
</style>
