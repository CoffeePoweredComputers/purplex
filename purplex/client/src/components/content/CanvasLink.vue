<template>
  <div class="canvas-link">
    <div
      v-if="courseSites.length > 1"
      class="canvas-link-row"
    >
      <label :for="`${id}-site`">{{ $t('admin.problemSets.canvasLink.courseSite') }}</label>
      <select
        :id="`${id}-site`"
        v-model="site"
        @change="load"
      >
        <option
          :value="null"
          disabled
        >
          {{ $t('admin.problemSets.canvasLink.chooseCourseSite') }}
        </option>
        <option
          v-for="option in courseSites"
          :key="option.id"
          :value="option.id"
        >
          {{ option.name }}
        </option>
      </select>
    </div>

    <p
      v-if="error"
      class="canvas-link-error"
      role="alert"
    >
      {{ error }}
    </p>
    <template v-else-if="address">
      <div class="canvas-link-row">
        <label :for="`${id}-address`">{{ $t('admin.problemSets.canvasLink.address') }}</label>
        <input
          :id="`${id}-address`"
          ref="addressInput"
          type="text"
          readonly
          :value="address"
          @focus="addressInput?.select()"
        >
        <button
          type="button"
          class="canvas-link-copy"
          @click="copy"
        >
          {{ copied ? $t('admin.problemSets.canvasLink.copied') : $t('admin.problemSets.canvasLink.copy') }}
        </button>
      </div>
      <p class="canvas-link-instruction">
        {{ $t('admin.problemSets.canvasLink.instruction') }}
      </p>
    </template>
  </div>
</template>

<script setup lang="ts">
/**
 * The address of one problem of a saved problem set, for an assignment in
 * Canvas. Asking the server for it creates it the first time.
 */
import { onMounted, ref, useId } from 'vue';
import { useI18n } from 'vue-i18n';
import { useContentContext } from '@/composables/useContentContext';
import type { LtiRegistration } from '@/services/contentService';
import type { APIError } from '@/types';
import { log } from '@/utils/logger';

/** Why the server gives no address, by the code of its answer. */
const REFUSALS: Record<string, string> = {
  embed_inactive: 'admin.problemSets.canvasLink.switchedOff',
  problem_inactive: 'admin.problemSets.canvasLink.problemInactive',
};

const props = defineProps<{
  problemSetSlug: string;
  problemSlug: string;
  /** At least one; with several, the instructor chooses. */
  courseSites: LtiRegistration[];
}>();

const { t } = useI18n();
const ctx = useContentContext();
const id = useId();

const site = ref<number | null>(props.courseSites.length === 1 ? props.courseSites[0].id : null);
const address = ref('');
const error = ref('');
const copied = ref(false);
const addressInput = ref<HTMLInputElement | null>(null);

async function load(): Promise<void> {
  const asked = site.value;
  if (asked === null) {return;}
  address.value = '';
  error.value = '';
  copied.value = false;
  try {
    const answer = await ctx.api.value.getLtiAddress(props.problemSetSlug, props.problemSlug, asked);
    // Another course site may have been chosen meanwhile.
    if (asked === site.value) {address.value = answer;}
  } catch (err) {
    log.error('Failed to get the Canvas link', { error: err });
    if (asked === site.value) {
      error.value = t(REFUSALS[(err as APIError).code ?? ''] ?? 'admin.problemSets.canvasLink.failed');
    }
  }
}

async function copy(): Promise<void> {
  try {
    await navigator.clipboard.writeText(address.value);
    copied.value = true;
  } catch (err) {
    // Not allowed here: leave it selected, to copy by hand.
    log.warn('Failed to copy to clipboard', { error: err });
    addressInput.value?.select();
  }
}

onMounted(load);
</script>

<style scoped>
.canvas-link {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
  width: 100%;
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
  text-align: left;
}

.canvas-link-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--spacing-sm);
}

.canvas-link-row input,
.canvas-link-row select {
  padding: var(--spacing-sm);
  background: var(--color-bg-input);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-xs);
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
}

.canvas-link-row input {
  flex: 1;
  min-width: 16rem;
}

.canvas-link-copy {
  padding: var(--spacing-sm) var(--spacing-md);
  background: var(--color-bg-hover);
  border: none;
  border-radius: var(--radius-xs);
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
  cursor: pointer;
}

.canvas-link-instruction,
.canvas-link-error {
  margin: 0;
}

.canvas-link-error {
  color: var(--color-error-text);
}
</style>
