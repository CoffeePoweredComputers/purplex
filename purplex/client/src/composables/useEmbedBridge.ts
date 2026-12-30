/**
 * Iframe side of the embed host bridge.
 *
 * The embed page (`/embed/<public_id>/`) talks to whatever page frames it with
 * SPLICE-shaped postMessage messages. Message shapes follow the SPLICE iframe
 * protocol specification:
 *   https://cssplice.org/slcp/iframe-protocol-specification.html
 * and the LTI `lti.frameResize` message that SPLICE reuses (we send `height`
 * only; the host keeps control of the width). The embed has a fixed height:
 * it sends `lti.frameResize` once, at load, and lays itself out inside
 * whatever height the frame then has. (A PrairieLearn embed may ask again for
 * more: `growFrame`.)
 *
 * Checked message by message against that specification (2026-12-19):
 * - `SPLICE.getState` {subject, message_id}: sent once, as soon as the page
 *   loads (before the visitor presses Start), which also tells the host the
 *   page is ready. No `domain_id`/`content_id`: the host then keys the state
 *   by the iframe URL, as the specification says.
 * - `SPLICE.getState.response` {subject, message_id, state, user_id?,
 *   context_id?, user_model?, error?}: matched by `message_id`; `state` is
 *   kept (an object, or a JSON string some hosts hand back), `null` or an
 *   `error` means no state. `user_id`, `context_id` and `user_model` are
 *   ignored: SPLICE identities are not signed, so the embed never uses them.
 * - `SPLICE.reportScoreAndState` {subject, message_id, score (0..1), state}.
 * - `SPLICE.sendEvent` {subject, message_id, name, data}.
 * - `lti.frameResize` {subject, message_id, height}: the specification lists
 *   `width` too; the embed leaves it out on purpose, so the host keeps
 *   control of the frame's width and the layout stays responsive (Canvas's
 *   `lti.frameResize` takes `height` alone as well).
 *
 * Rules:
 * - Nothing here is ever waited on. `SPLICE.getState` is sent once on start;
 *   if a reply comes it is matched by `message_id`, if none comes the page
 *   works the same.
 * - Incoming messages are accepted only from `window.parent`, only with the
 *   expected shape, and only as a reply to our own pending `getState`.
 * - When the page is not framed every method is a no-op.
 * - Outgoing messages use target origin `*`: a demo embed may sit on any site,
 *   so the parent origin is unknown. Nothing secret is sent.
 *
 * PrairieLearn embeds (`acceptLaunch`): the host (the pl-purplex element's
 * page) hands the page its signed launch with `purplex.launch`
 * {subject, launch}, from `window.parent`, at any time (typically in reply to
 * `SPLICE.getState`). The first well-formed one is kept (`launch`), later
 * ones are ignored, and from then on every message goes only to the origin
 * that sent it (`targetOrigin`), never `*`: `SPLICE.reportScoreAndState`
 * then carries a signed `score_token` that only that page should see. The
 * launch is trusted for its signature (checked by the server), not for the
 * origin it came from; CSP frame-ancestors already limits who the parent
 * can be. Hosts that do not know `score_token` ignore it.
 *
 * LTI embeds (`splice: false`): the host is an LMS such as Canvas, which knows
 * `lti.frameResize` and none of the SPLICE messages, and gets scores from our
 * server. Only `lti.frameResize` is sent, and nothing is listened for.
 */
import { getCurrentScope, onScopeDispose, readonly, ref, type Ref } from 'vue'
import { log } from '../utils/logger'

export const SPLICE_GET_STATE = 'SPLICE.getState'
export const SPLICE_GET_STATE_RESPONSE = 'SPLICE.getState.response'
export const SPLICE_REPORT_SCORE_AND_STATE = 'SPLICE.reportScoreAndState'
export const SPLICE_SEND_EVENT = 'SPLICE.sendEvent'
export const LTI_FRAME_RESIZE = 'lti.frameResize'
/** PrairieLearn host → embed: the signed launch (pl_protocol.py). */
export const PURPLEX_LAUNCH = 'purplex.launch'
/** Longest launch accepted (pl_protocol.MAX_TOKEN_CHARS). */
export const MAX_LAUNCH_CHARS = 4096

/** Lifecycle events the embed reports with `SPLICE.sendEvent`. */
export type EmbedLifecycleEvent = 'loaded' | 'submitted' | 'graded'

/** Small, flat, structured-clone-safe state object sent with a score. */
export type EmbedBridgeState = Record<string, string | number | boolean | null>

export interface ReportScoreMessage {
  subject: typeof SPLICE_REPORT_SCORE_AND_STATE
  message_id: string
  /** Normalised to 0..1. */
  score: number
  state: EmbedBridgeState
  /** Signed score for hosts that grant credit (later phases). Optional. */
  score_token?: string
}

export interface ReportScoreOptions {
  state?: EmbedBridgeState
  scoreToken?: string
}

export interface EmbedBridgeOptions {
  /** The iframe's window; defaults to the global `window`. For tests. */
  win?: Window
  /** Accept a `purplex.launch` from the host (PrairieLearn embeds). */
  acceptLaunch?: boolean
  /** Speak SPLICE with the host (default); false for an LTI platform. */
  splice?: boolean
}

export interface EmbedBridge {
  /** True when the page runs inside a frame. */
  readonly framed: boolean
  /**
   * State from the host's `SPLICE.getState.response` (an object or a JSON
   * string, unchecked: see embedState.ts); null until one arrives.
   */
  readonly hostState: Readonly<Ref<unknown>>
  /** The launch from `purplex.launch` (acceptLaunch only); null until one arrives. */
  readonly launch: Readonly<Ref<string | null>>
  reportScore: (earned: number, possible: number, options?: ReportScoreOptions) => void
  sendEvent: (name: EmbedLifecycleEvent, data?: EmbedBridgeState) => void
  /** Ask the host for this frame height (lti.frameResize). Sent at most once. */
  requestFrameHeight: (height: number) => void
  /** Ask for a taller frame than any asked for before (PrairieLearn embeds). */
  growFrame: (height: number) => void
  dispose: () => void
}

let messageCounter = 0

function newMessageId(win: Window): string {
  messageCounter += 1
  const uuid = win.crypto?.randomUUID?.()
  return uuid ?? `plx-${Date.now().toString(36)}-${messageCounter}-${Math.random().toString(36).slice(2)}`
}

/**
 * Normalise `earned / possible` to a score in 0..1.
 * Non-finite input or a non-positive `possible` gives 0.
 */
export function normaliseScore(earned: number, possible: number): number {
  if (!Number.isFinite(earned) || !Number.isFinite(possible) || possible <= 0) {
    return 0
  }
  return Math.min(1, Math.max(0, earned / possible))
}

function isFramed(win: Window): boolean {
  try {
    return win.parent !== win && win.parent !== null
  } catch {
    return false
  }
}

export function useEmbedBridge(options: EmbedBridgeOptions = {}): EmbedBridge {
  const win = options.win ?? window
  const framed = isFramed(win)
  const hostState = ref<unknown>(null)
  const launch = ref<string | null>(null)
  const acceptLaunch = options.acceptLaunch === true
  const splice = options.splice !== false
  let targetOrigin = '*'
  let heightRequested = false
  let tallestRequested = 0
  let pendingGetStateId: string | null = null
  let disposed = false

  function post(message: { subject: string } & Record<string, unknown>): void {
    if (!framed || disposed || (!splice && message.subject !== LTI_FRAME_RESIZE)) {
      return
    }
    try {
      win.parent.postMessage(message, targetOrigin)
    } catch (error) {
      // Never let a host problem break the page.
      log.warn('Embed bridge: postMessage failed', { subject: message.subject, error })
    }
  }

  function takeLaunch(event: MessageEvent, msg: Record<string, unknown>): void {
    const value = msg.launch
    if (
      launch.value !== null ||
      typeof value !== 'string' ||
      value === '' ||
      value.length > MAX_LAUNCH_CHARS ||
      typeof event.origin !== 'string' ||
      !/^https?:\/\//.test(event.origin)
    ) {
      return
    }
    targetOrigin = event.origin
    launch.value = value
  }

  function onMessage(event: MessageEvent): void {
    if (event.source !== win.parent) {
      return
    }
    const data: unknown = event.data
    if (typeof data !== 'object' || data === null) {
      return
    }
    const msg = data as Record<string, unknown>
    if (acceptLaunch && msg.subject === PURPLEX_LAUNCH) {
      takeLaunch(event, msg)
      return
    }
    if (pendingGetStateId === null) {
      return
    }
    if (msg.subject !== SPLICE_GET_STATE_RESPONSE || msg.message_id !== pendingGetStateId) {
      return
    }
    pendingGetStateId = null
    const state = msg.state
    const usable = (typeof state === 'object' && state !== null) || typeof state === 'string'
    hostState.value = msg.error === undefined && usable ? state : null
  }

  function reportScore(earned: number, possible: number, opts: ReportScoreOptions = {}): void {
    const message: ReportScoreMessage = {
      subject: SPLICE_REPORT_SCORE_AND_STATE,
      message_id: newMessageId(win),
      score: normaliseScore(earned, possible),
      state: { ...(opts.state ?? {}) },
    }
    if (typeof opts.scoreToken === 'string' && opts.scoreToken !== '') {
      message.score_token = opts.scoreToken
    }
    post({ ...message })
  }

  function sendEvent(name: EmbedLifecycleEvent, data: EmbedBridgeState = {}): void {
    post({ subject: SPLICE_SEND_EVENT, message_id: newMessageId(win), name, data: { ...data } })
  }

  function requestFrameHeight(height: number): void {
    const px = Math.ceil(height)
    if (heightRequested || !Number.isFinite(px) || px <= 0) {
      return
    }
    heightRequested = true
    tallestRequested = px
    post({ subject: LTI_FRAME_RESIZE, message_id: newMessageId(win), height: px })
  }

  function growFrame(height: number): void {
    const px = Math.ceil(height)
    if (!Number.isFinite(px) || px <= tallestRequested) {
      return
    }
    tallestRequested = px
    post({ subject: LTI_FRAME_RESIZE, message_id: newMessageId(win), height: px })
  }

  function dispose(): void {
    if (disposed) {
      return
    }
    if (framed) {
      win.removeEventListener('message', onMessage)
    }
    pendingGetStateId = null
    disposed = true
  }

  if (framed && splice) {
    win.addEventListener('message', onMessage)
    pendingGetStateId = newMessageId(win)
    post({ subject: SPLICE_GET_STATE, message_id: pendingGetStateId })
  }

  if (getCurrentScope()) {
    onScopeDispose(dispose)
  }

  return {
    framed,
    hostState: readonly(hostState),
    launch: readonly(launch),
    reportScore,
    sendEvent,
    requestFrameHeight,
    growFrame,
    dispose,
  }
}
