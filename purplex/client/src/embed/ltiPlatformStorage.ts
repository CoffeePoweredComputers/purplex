/**
 * The start of an LTI embed: the one-time launch code in the page's address,
 * and the login state the platform kept for us.
 *
 * The platform (Canvas, say) opened this page through
 * /embed/lti/login/ and /embed/lti/launch/ (purplex/embed/lti_views.py). The
 * launch code alone is not enough for a session: the browser must also show
 * it is the one that started the login. The login page (public/lti-login.js)
 * had the platform keep a state for that in the platform's own storage,
 * because a page in a frame of another site often has no cookies. This is LTI
 * Platform Storage, postMessage to a frame of the platform:
 *   https://www.imsglobal.org/spec/lti-pm-s/v0p1
 *   {subject: 'lti.put_data' | 'lti.get_data', message_id, key, value?}
 *   → {subject: '<subject>.response', message_id, key, value?, error?}
 *
 * Messages go to, and answers are taken from, the platform's own origin only
 * (the origin of its authorization address, which the server puts in the
 * page). Without storage or an answer there is no state, and the server falls
 * back on the login cookie.
 */

/** What the address of an LTI embed page carries after the `#`. */
export interface LtiTicket {
  /** One-time code, traded for the visitor's session. */
  code: string
  /** Name of the frame that keeps the state; '' when the platform has none. */
  target: string
  /** The key the state is kept under. */
  key: string
}

/** What opens an identified session (POST /api/embed/session/). */
export interface LtiLaunch {
  launch: string
  state?: string
}

/** When to ask, in ms: the platform's frame may still be loading. */
const ASK_AT = [0, 250, 750, 1750]
const GIVE_UP_AT = 3000

/** The launch in the page's address, which is cleaned at once; or null. */
export function takeLtiTicket(win: Window = window): LtiTicket | null {
  const fragment = new URLSearchParams(win.location.hash.slice(1))
  const code = fragment.get('lti')
  if (!code) {
    return null
  }
  win.history.replaceState(win.history.state, '', win.location.pathname + win.location.search)
  return { code, target: fragment.get('target') ?? '', key: fragment.get('key') ?? '' }
}

/**
 * The platform's storage frame; or, when it cannot be reached by name (it may
 * still be loading), every frame it can be: only one at the platform's origin
 * gets the message. Never the course page itself unless the platform names it:
 * where it is on that origin too, it answers from another, empty store.
 */
function storageWindows(win: Window, target: string): Window[] {
  if (target === '_parent') {
    return [win.parent]
  }
  try {
    const named = (win.parent.frames as unknown as Record<string, Window | undefined>)[target]
    if (named) {
      return [named]
    }
  } catch {
    // Not reachable by name from another origin.
  }
  const frames = Array.from({ length: win.parent.length }, (_, index) => win.parent[index])
  return frames.filter(frame => frame !== win)
}

/** The state kept at login, which is then deleted; null when there is none. */
export function takeStoredState(
  ticket: LtiTicket,
  platformOrigin: string,
  win: Window = window
): Promise<string | null> {
  if (!ticket.target || !ticket.key || !platformOrigin || win.parent === win) {
    return Promise.resolve(null)
  }
  const send = (message: Record<string, string | null>) =>
    storageWindows(win, ticket.target).forEach(target =>
      target.postMessage({ key: ticket.key, ...message }, platformOrigin)
    )
  const messageId = `${ticket.key}-get`

  return new Promise(resolve => {
    const timers = ASK_AT.map(ms =>
      win.setTimeout(() => send({ subject: 'lti.get_data', message_id: messageId }), ms)
    )
    timers.push(win.setTimeout(() => finish(null), GIVE_UP_AT))

    function finish(state: string | null): void {
      timers.forEach(timer => win.clearTimeout(timer))
      win.removeEventListener('message', onMessage)
      if (state !== null) {
        send({ subject: 'lti.put_data', message_id: `${ticket.key}-delete`, value: null })
      }
      resolve(state)
    }

    function onMessage(event: MessageEvent): void {
      const answer = event.data as { message_id?: unknown; value?: unknown } | null
      if (
        event.origin === platformOrigin &&
        typeof answer === 'object' &&
        answer?.message_id === messageId
      ) {
        finish(typeof answer.value === 'string' && answer.value !== '' ? answer.value : null)
      }
    }
    win.addEventListener('message', onMessage)
  })
}

/** Everything the session needs, from the address and the storage; or null
 *  when the page was not opened by a launch. */
export async function takeLtiLaunch(
  ticket: LtiTicket | null,
  platformOrigin: string,
  win: Window = window
): Promise<LtiLaunch | null> {
  if (!ticket) {
    return null
  }
  const state = await takeStoredState(ticket, platformOrigin, win)
  return { launch: ticket.code, ...(state ? { state } : {}) }
}
