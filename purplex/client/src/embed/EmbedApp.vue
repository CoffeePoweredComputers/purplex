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

      <form
        v-else-if="screen === 'consent' && consent"
        class="embed-notice embed-consent"
        @submit.prevent="submitConsent"
      >
        <h1 class="embed-notice-title">
          {{ $t('embed.notice.title') }}
        </h1>
        <p class="embed-notice-body">
          {{ $t('embed.pl.consentBody') }}
        </p>
        <label
          v-if="consent.askAi"
          class="embed-consent-item"
        >
          <input
            v-model="consent.ai"
            type="checkbox"
            name="ai_processing"
          >
          <span>
            {{ $t('auth.consent.aiProcessing') }}
            <small class="embed-consent-detail">{{ $t('auth.consent.aiProcessingDetail') }}</small>
            <small class="embed-consent-detail">{{ $t('embed.pl.aiRequired') }}</small>
          </span>
        </label>
        <label
          v-if="consent.askResearch"
          class="embed-consent-item"
        >
          <input
            v-model="consent.research"
            type="checkbox"
            name="research_use"
          >
          <span>
            {{ $t('auth.consent.researchUse') }}
            <small class="embed-consent-detail">{{ $t('auth.consent.researchUseDetail') }}</small>
            <small class="embed-consent-detail">{{ $t('embed.pl.researchOptional') }}</small>
          </span>
        </label>
        <button
          class="embed-start"
          type="submit"
          :disabled="consent.askAi && !consent.ai"
        >
          {{ $t('common.continue') }}
        </button>
      </form>

      <p
        v-else-if="screen === 'waiting'"
        class="embed-status"
        role="status"
        aria-live="polite"
      >
        {{ $t('embed.pl.waiting') }}
      </p>

      <p
        v-else-if="screen === 'noLaunch'"
        class="embed-message is-warning"
        role="alert"
      >
        {{ $t('embed.pl.noLaunch') }}
      </p>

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
      ref="problemView"
      v-else-if="problem"
      :problem="problem"
      :bridge="bridge"
      :score-token="identified ? session.scoreToken : undefined"
      :grow-frame="identified"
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
 *
 * A PrairieLearn embed (`mode="pl"`) shows no notice: it waits for the signed
 * launch from the host page (`purplex.launch`), opens an identified session
 * with it, asks for the consent the student has not given yet (AI processing
 * when the problem needs it; research use, optional), then shows the
 * problem, with the student's last submission and its result: PrairieLearn
 * reloads its page to record a score, which starts this page over. Its scores
 * carry a signed `score_token`, and its frame grows to fit the problem.
 */
import axios from 'axios'
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ActivityProblem } from '@/components/activities/types'
import NotificationToast from '@/components/NotificationToast.vue'
import { useEmbedBridge } from '@/composables/useEmbedBridge'
import { log } from '@/utils/logger'
import EmbedProblem from './EmbedProblem.vue'
import { EMBED_MESSAGE_KEYS, embedProblemKind, type EmbedProblemKind } from './embedErrors'
import { DEFAULT_FRAME_HEIGHT } from './embedLayout'
import { isEmbeddableType } from './embedResults'
import { type EmbedConsentStatus, type EmbedSession, PROBLEM_URL } from './embedSession'

type IdentifiedSession = Pick<
  EmbedSession,
  'setLaunch' | 'consentStatus' | 'recordConsent' | 'lastSubmission' | 'scoreToken'
>

const props = withDefaults(
  defineProps<{
    session: Pick<EmbedSession, 'grantConsent'> & Partial<IdentifiedSession>
    /** Height in px the page asks the host for (embedLayout.ts). */
    frameHeight?: number
    /** "pl": a PrairieLearn embed (identified, signed launch and scores). */
    mode?: 'demo' | 'pl'
    /** How long a PrairieLearn embed waits for its launch, in ms. */
    launchTimeout?: number
  }>(),
  { frameHeight: DEFAULT_FRAME_HEIGHT, mode: 'demo', launchTimeout: 20_000 }
)

type Screen =
  | 'notice'
  | 'waiting'
  | 'noLaunch'
  | 'consent'
  | 'loading'
  | 'error'
  | 'unsupported'
  | 'problem'

const identified = props.mode === 'pl'
const screen = ref<Screen>(identified ? 'waiting' : 'notice')
const errorKind = ref<EmbedProblemKind>('generic')
const problem = ref<ActivityProblem | null>(null)
const problemView = ref<InstanceType<typeof EmbedProblem> | null>(null)
const bridge = useEmbedBridge({ acceptLaunch: identified })
const consent = ref<{
  askAi: boolean
  askResearch: boolean
  ai: boolean
  research: boolean
} | null>(null)
let launchTimer: ReturnType<typeof setTimeout> | null = null

function fail(error: unknown): void {
  log.warn('Embed start failed', error)
  errorKind.value = embedProblemKind(error)
  screen.value = 'error'
}

/**
 * Show the student's last submission in the problem, which is already on the
 * page: they work on without it while it loads, and when it cannot be had.
 * Returns its id once it shows, for the host to compare with its own record.
 */
async function restoreLastSubmission(): Promise<string | undefined> {
  try {
    const last = await props.session.lastSubmission?.()
    await nextTick()
    return last && problemView.value?.restore(last) ? last.submission_id : undefined
  } catch (error) {
    log.warn('Embed: last submission unavailable', error)
    return undefined
  }
}

async function loadProblem(): Promise<void> {
  const { data } = await axios.get<ActivityProblem>(PROBLEM_URL)
  problem.value = data
  screen.value = isEmbeddableType(data.problem_type) ? 'problem' : 'unsupported'
  const restored =
    identified && screen.value === 'problem' ? await restoreLastSubmission() : undefined
  bridge.sendEvent('loaded', {
    problem_type: data.problem_type,
    ...(restored ? { submission_id: restored } : {}),
  })
}

async function start(): Promise<void> {
  screen.value = 'loading'
  try {
    await props.session.grantConsent()
    await loadProblem()
  } catch (error) {
    fail(error)
  }
}

/** What the consent screen must still ask, or null when nothing. */
function consentToAsk(status: EmbedConsentStatus) {
  const askAi = status.ai_processing.required && !status.ai_processing.granted
  const askResearch = !status.research_use.decided
  if (!askAi && !askResearch) {
    return null
  }
  return { askAi, askResearch, ai: false, research: false }
}

async function startIdentified(launch: string): Promise<void> {
  if (launchTimer) {
    clearTimeout(launchTimer)
    launchTimer = null
  }
  screen.value = 'loading'
  try {
    props.session.setLaunch?.(launch)
    const status = await props.session.consentStatus!()
    consent.value = consentToAsk(status)
    if (consent.value) {
      screen.value = 'consent'
      return
    }
    await loadProblem()
  } catch (error) {
    fail(error)
  }
}

async function submitConsent(): Promise<void> {
  const answers = consent.value
  if (!answers || (answers.askAi && !answers.ai)) {
    return
  }
  screen.value = 'loading'
  try {
    await props.session.recordConsent!({
      ...(answers.askAi ? { ai_processing: answers.ai } : {}),
      ...(answers.askResearch ? { research_use: answers.research } : {}),
    })
    await loadProblem()
  } catch (error) {
    fail(error)
  }
}

if (identified) {
  watch(
    () => bridge.launch?.value ?? null,
    launch => {
      if (launch && screen.value === 'waiting') {
        void startIdentified(launch)
      }
    },
    { immediate: true }
  )
}

onMounted(() => {
  bridge.requestFrameHeight(props.frameHeight)
  if (identified && screen.value === 'waiting') {
    launchTimer = setTimeout(() => {
      if (screen.value === 'waiting') {
        screen.value = 'noLaunch'
      }
    }, props.launchTimeout)
  }
})

onBeforeUnmount(() => {
  if (launchTimer) {
    clearTimeout(launchTimer)
  }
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

.embed-consent-item {
  display: flex;
  gap: var(--spacing-sm);
  align-items: flex-start;
  line-height: 1.5;
  cursor: pointer;
}

.embed-consent-item input {
  margin-top: var(--spacing-xs);
}

.embed-consent-detail {
  display: block;
  font-size: var(--font-size-sm);
  color: var(--color-text-primary);
}

.embed-start:disabled {
  cursor: not-allowed;
  opacity: 0.6;
  box-shadow: none;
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
