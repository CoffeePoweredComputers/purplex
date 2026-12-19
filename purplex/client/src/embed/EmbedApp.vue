<template>
  <main class="embed-app">
    <div
      v-if="screen !== 'problem'"
      class="embed-centre"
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
    </div>

    <EmbedProblem
      v-else-if="problem"
      :problem="problem"
      :bridge="bridge"
    />

    <!-- Hint messages (HintButton reports through useNotification) -->
    <NotificationToast />
  </main>
</template>

<script setup lang="ts">
/**
 * The embed page: a notice the visitor accepts with Start, then the embed's
 * one problem. No router, store, Firebase, header or footer.
 *
 * The page has a fixed height: it asks the host for `frameHeight` once, at
 * load (lti.frameResize), then fills whatever height the frame has; nothing
 * in it changes the frame's size. It reports the score of every graded
 * submission (SPLICE.reportScoreAndState).
 */
import axios from 'axios'
import { onMounted, ref } from 'vue'
import type { ActivityProblem } from '@/components/activities/types'
import NotificationToast from '@/components/NotificationToast.vue'
import { useEmbedBridge } from '@/composables/useEmbedBridge'
import { log } from '@/utils/logger'
import EmbedProblem from './EmbedProblem.vue'
import { EMBED_MESSAGE_KEYS, embedProblemKind, type EmbedProblemKind } from './embedErrors'
import { DEFAULT_FRAME_HEIGHT } from './embedLayout'
import { isEmbeddableType } from './embedResults'
import { type EmbedSession, PROBLEM_URL } from './embedSession'

const props = withDefaults(
  defineProps<{
    session: Pick<EmbedSession, 'grantConsent'>
    /** Height in px the page asks the host for (embedLayout.ts). */
    frameHeight?: number
  }>(),
  { frameHeight: DEFAULT_FRAME_HEIGHT }
)

type Screen = 'notice' | 'loading' | 'error' | 'unsupported' | 'problem'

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
  bridge.requestFrameHeight(props.frameHeight)
})
</script>

<style>
/* The embed page never scrolls: its panes do. */
html,
body,
#embed-app {
  height: 100%;
  overflow: hidden;
}

/*
 * No gray text in the embed. The shared components it shows write hints,
 * labels and descriptions in the theme's secondary, tertiary and muted
 * colours; on this page (which never shows the main app) those are the
 * primary text colour, in either theme. Set on <body>, so they follow the
 * theme set on <html>, and modals teleported to <body> follow too.
 */
body {
  --color-text-secondary: var(--color-text-primary);
  --color-text-tertiary: var(--color-text-primary);
  --color-text-muted: var(--color-text-primary);

  min-height: 0;
}
</style>

<style scoped>
.embed-app {
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  height: 100%;
  padding: var(--spacing-sm);
  color: var(--color-text-primary);
  text-align: left;
}

.embed-centre {
  display: flex;
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}

.embed-centre > * {
  /* Centred, and still reachable by scrolling in a very short frame. */
  margin: auto;
  max-width: 40rem;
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
  padding: var(--spacing-lg);
}

.embed-message {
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
