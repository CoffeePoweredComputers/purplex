<template>
  <main
    ref="root"
    class="embed-app"
  >
    <section
      v-if="screen === 'notice'"
      class="embed-notice"
    >
      <h1 class="embed-notice-title">
        {{ $t('embed.notice.title') }}
      </h1>
      <p class="embed-notice-body">
        {{ $t('embed.notice.body') }}
      </p>
      <button
        class="embed-start"
        type="button"
        @click="start"
      >
        {{ $t('embed.notice.start') }}
      </button>
    </section>

    <p
      v-else-if="screen === 'loading'"
      class="embed-status"
      role="status"
      aria-live="polite"
    >
      {{ $t('embed.loading') }}
    </p>

    <p
      v-else-if="screen === 'error'"
      class="embed-message"
      :class="errorKind === 'limit' ? 'is-error' : 'is-warning'"
      role="alert"
    >
      {{ $t(EMBED_MESSAGE_KEYS[errorKind]) }}
    </p>

    <p
      v-else-if="screen === 'unsupported'"
      class="embed-message is-warning"
      role="alert"
    >
      {{ $t('embed.unsupported') }}
    </p>

    <EmbedProblem
      v-else-if="problem"
      :problem="problem"
      :bridge="bridge"
    />
  </main>
</template>

<script setup lang="ts">
/**
 * The embed page: a notice the visitor accepts with Start, then the embed's
 * one problem. No router, store, Firebase, header or footer; the page reports
 * its content height to the host (lti.frameResize) and the score of every
 * graded submission (SPLICE.reportScoreAndState).
 */
import axios from 'axios'
import { onMounted, ref } from 'vue'
import type { ActivityProblem } from '@/components/activities/types'
import { useEmbedBridge } from '@/composables/useEmbedBridge'
import { log } from '@/utils/logger'
import EmbedProblem from './EmbedProblem.vue'
import { EMBED_MESSAGE_KEYS, embedProblemKind, type EmbedProblemKind } from './embedErrors'
import { isEmbeddableType } from './embedResults'
import { type EmbedSession, PROBLEM_URL } from './embedSession'

const props = defineProps<{
  session: Pick<EmbedSession, 'grantConsent'>
}>()

type Screen = 'notice' | 'loading' | 'error' | 'unsupported' | 'problem'

const root = ref<HTMLElement | null>(null)
const screen = ref<Screen>('notice')
const errorKind = ref<EmbedProblemKind>('generic')
const problem = ref<ActivityProblem | null>(null)
const bridge = useEmbedBridge()

async function start(): Promise<void> {
  screen.value = 'loading'
  try {
    await props.session.grantConsent()
    const { data } = await axios.get<ActivityProblem>(PROBLEM_URL)
    problem.value = data
    screen.value = isEmbeddableType(data.problem_type) ? 'problem' : 'unsupported'
    bridge.sendEvent('loaded', { problem_type: data.problem_type })
  } catch (error) {
    log.warn('Embed start failed', error)
    errorKind.value = embedProblemKind(error)
    screen.value = 'error'
  }
}

onMounted(() => {
  if (root.value) {
    bridge.observeResize(root.value)
  }
})
</script>

<style scoped>
.embed-app {
  box-sizing: border-box;
  width: 100%;
  max-width: 960px;
  margin: 0 auto;
  padding: var(--spacing-md);
  color: var(--color-text-primary);
  text-align: left;
}

.embed-notice {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
  padding: var(--spacing-lg);
  background: var(--color-bg-panel);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-md);
}

.embed-notice-title {
  font-size: var(--font-size-md);
  font-weight: 600;
}

.embed-notice-body {
  margin: 0;
  line-height: 1.5;
}

.embed-start {
  align-self: flex-start;
  padding: var(--spacing-sm) var(--spacing-xl);
  background: var(--gradient-primary);
  color: var(--color-text-on-filled);
  border: none;
  font-weight: 600;
  box-shadow: var(--shadow-accent);
}

.embed-status {
  margin: 0;
  padding: var(--spacing-lg);
}

.embed-message {
  margin: 0;
  padding: var(--spacing-md) var(--spacing-lg);
  border-radius: var(--radius-base);
}

.embed-message.is-warning {
  background: var(--color-warning-bg);
  color: var(--color-warning-text);
  border: 1px solid var(--color-warning-border);
}

.embed-message.is-error {
  background: var(--color-error-bg);
  color: var(--color-error-text);
  border: 1px solid var(--color-error-border);
}
</style>
