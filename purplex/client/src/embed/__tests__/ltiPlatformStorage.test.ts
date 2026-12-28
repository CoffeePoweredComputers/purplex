/**
 * The login state in the platform's storage: how the login page
 * (public/lti-login.js) puts it there and the embed page takes it back,
 * against a fake platform frame that answers as Canvas does.
 */
import { readFileSync } from 'fs'
import { resolve } from 'path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { takeLtiLaunch, takeLtiTicket, takeStoredState } from '../ltiPlatformStorage'

const PLATFORM = 'https://sso.example.edu'
const KEY = 'purplex_state_1'
const TICKET = { code: 'code', target: 'post_message_forwarding', key: KEY }

interface StorageMessage {
  subject: string
  message_id: string
  key: string
  value?: string | null
}

interface FakeOptions {
  /** Whether the frame can be reached by its name from another origin. */
  named?: boolean
  /** When the platform's frame starts to listen, in ms. */
  loadsAfter?: number
  /** Answers a message (null: no answer). Default: as Canvas's storage. */
  answer?: (message: StorageMessage) => Record<string, unknown> | null
  /** Origin the answers come from. */
  from?: string
  /** The course page is on the platform's origin too, and answers from a
   *  store of its own (a Canvas on one host). */
  courseAnswers?: boolean
}

/** A tool frame in a course page, next to the platform's storage frame. */
function courseSite(options: FakeOptions = {}) {
  const { named = true, loadsAfter = 0, from = PLATFORM } = options
  const stored = new Map<string, string>()
  const received: StorageMessage[] = []
  let listening = loadsAfter === 0
  if (!listening) {
    setTimeout(() => (listening = true), loadsAfter)
  }

  const target = new EventTarget()
  const deliver = (data: unknown, origin: string) =>
    target.dispatchEvent(Object.assign(new Event('message'), { data, origin }))

  const canvas = (message: StorageMessage) => {
    const reply = { subject: `${message.subject}.response`, message_id: message.message_id }
    if (message.subject === 'lti.get_data') {
      return { ...reply, key: message.key, value: stored.get(message.key) ?? null }
    }
    if (message.value) {
      stored.set(message.key, message.value)
    } else {
      stored.delete(message.key)
    }
    return { ...reply, key: message.key, value: message.value }
  }
  const storageFrame = {
    postMessage: vi.fn((message: StorageMessage, origin: string) => {
      if (!listening || origin !== PLATFORM) {
        return
      }
      received.push(message)
      const answer = (options.answer ?? canvas)(message)
      if (answer) {
        setTimeout(() => deliver(answer, from), 5)
      }
    }),
  }
  // Any other window: a message for the platform's origin never reaches it.
  const otherFrame = { postMessage: vi.fn() }
  const win = Object.assign(target, {
    setTimeout: (run: () => void, ms: number) => setTimeout(run, ms),
    clearTimeout: (timer: ReturnType<typeof setTimeout>) => clearTimeout(timer),
    location: { replace: vi.fn() },
  }) as unknown as Window & { parent: unknown }
  const parent = {
    length: 3,
    0: otherFrame,
    1: win,
    2: storageFrame,
    frames: named ? { post_message_forwarding: storageFrame } : {},
    postMessage: vi.fn((message: StorageMessage) => {
      if (options.courseAnswers) {
        const { subject, message_id, key, value = null } = message
        setTimeout(() => deliver({ subject: `${subject}.response`, message_id, key, value }, from), 1)
      }
    }),
  }
  ;(win as { parent: unknown }).parent = parent
  return { win: win as Window, parent, storageFrame, otherFrame, stored, received, deliver }
}

beforeEach(() => {
  vi.useFakeTimers()
})
afterEach(() => {
  vi.useRealTimers()
})

describe('takeLtiTicket', () => {
  function page(hash: string) {
    const history = { state: null, replaceState: vi.fn() }
    const location = { hash, pathname: '/embed/abc/', search: '?theme=light' }
    return { win: { history, location } as unknown as Window, history }
  }

  it('reads the launch and takes it out of the address', () => {
    const { win, history } = page('#lti=code&target=post_message_forwarding&key=purplex_state_1')
    expect(takeLtiTicket(win)).toEqual(TICKET)
    expect(history.replaceState).toHaveBeenCalledWith(null, '', '/embed/abc/?theme=light')
  })

  it('works without storage', () => {
    expect(takeLtiTicket(page('#lti=code').win)).toEqual({ code: 'code', target: '', key: '' })
  })

  it.each(['', '#', '#section', '#lti='])('finds none in "%s"', hash => {
    const { win, history } = page(hash)
    expect(takeLtiTicket(win)).toBeNull()
    expect(history.replaceState).not.toHaveBeenCalled()
  })
})

describe('takeStoredState', () => {
  it.each([true, false])('returns the state and deletes it (frame reachable: %s)', async named => {
    const site = courseSite({ named })
    site.stored.set(KEY, 'the-state')
    const taken = takeStoredState(TICKET, PLATFORM, site.win)
    await vi.advanceTimersByTimeAsync(20)
    expect(await taken).toBe('the-state')
    expect(site.stored.size).toBe(0)
    // Only ever addressed to the platform's origin.
    for (const frame of [site.storageFrame, site.otherFrame, site.parent]) {
      for (const [, origin] of frame.postMessage.mock.calls) {
        expect(origin).toBe(PLATFORM)
      }
    }
    expect(site.otherFrame.postMessage.mock.calls.length > 0).toBe(!named)
  })

  it('asks again while the frame of the platform is still loading', async () => {
    const site = courseSite({ loadsAfter: 600 })
    site.stored.set(KEY, 'the-state')
    const taken = takeStoredState(TICKET, PLATFORM, site.win)
    await vi.advanceTimersByTimeAsync(800)
    expect(await taken).toBe('the-state')
  })

  it('never asks the course page, which keeps another store', async () => {
    const site = courseSite({ named: false, courseAnswers: true })
    site.stored.set(KEY, 'the-state')
    const taken = takeStoredState(TICKET, PLATFORM, site.win)
    await vi.advanceTimersByTimeAsync(20)
    expect(await taken).toBe('the-state')
    expect(site.parent.postMessage).not.toHaveBeenCalled()
  })

  it('asks the parent when the platform names it as the storage', async () => {
    const site = courseSite()
    const taken = takeStoredState({ ...TICKET, target: '_parent' }, PLATFORM, site.win)
    await vi.advanceTimersByTimeAsync(10)
    expect(site.parent.postMessage).toHaveBeenCalledWith(
      { subject: 'lti.get_data', message_id: `${KEY}-get`, key: KEY },
      PLATFORM
    )
    await vi.advanceTimersByTimeAsync(3000)
    expect(await taken).toBeNull()
  })

  it.each<[string, FakeOptions]>([
    ['never answers', { answer: () => null }],
    ['is another origin', { from: 'https://evil.example' }],
    ['answers something else', { answer: () => ({ message_id: 'other', value: 'x' }) }],
  ])('gives up after a few seconds when the frame %s', async (_label, options) => {
    const site = courseSite(options)
    const taken = takeStoredState(TICKET, PLATFORM, site.win)
    await vi.advanceTimersByTimeAsync(3000)
    expect(await taken).toBeNull()
  })

  it('has none when the platform answers that it has none', async () => {
    const site = courseSite()
    const taken = takeStoredState(TICKET, PLATFORM, site.win)
    await vi.advanceTimersByTimeAsync(20)
    expect(await taken).toBeNull()
    expect(site.received.map(message => message.subject)).toEqual(['lti.get_data'])
  })

  it('asks nobody without a storage frame, a platform or a parent', async () => {
    const site = courseSite()
    expect(await takeStoredState({ ...TICKET, target: '' }, PLATFORM, site.win)).toBeNull()
    expect(await takeStoredState(TICKET, '', site.win)).toBeNull()
    ;(site.win as { parent: unknown }).parent = site.win
    expect(await takeStoredState(TICKET, PLATFORM, site.win)).toBeNull()
    expect(site.storageFrame.postMessage).not.toHaveBeenCalled()
  })
})

describe('takeLtiLaunch', () => {
  it('is null when the page was not opened by a launch', async () => {
    expect(await takeLtiLaunch(null, PLATFORM)).toBeNull()
  })

  it('has the state only when the platform kept it', async () => {
    const site = courseSite()
    site.stored.set(KEY, 'the-state')
    const first = takeLtiLaunch(TICKET, PLATFORM, site.win)
    await vi.advanceTimersByTimeAsync(20)
    expect(await first).toEqual({ launch: 'code', state: 'the-state' })
    const second = takeLtiLaunch(TICKET, PLATFORM, site.win)
    await vi.advanceTimersByTimeAsync(20)
    expect(await second).toEqual({ launch: 'code' })
  })
})

describe('the login page (public/lti-login.js)', () => {
  const SCRIPT = readFileSync(resolve(__dirname, '../../../public/lti-login.js'), 'utf-8')
  const AUTHORIZE = `${PLATFORM}/authorize?state=the-state`

  function open(site: ReturnType<typeof courseSite>, storageTarget = TICKET.target) {
    const dataset = {
      authorizeUrl: AUTHORIZE,
      platformOrigin: PLATFORM,
      storageTarget,
      storageKey: KEY,
      state: 'the-state',
    }
    // The page's script, with this window and this <script> element.
    new Function('window', 'document', SCRIPT)(site.win, { currentScript: { dataset } })
    return site.win.location.replace as unknown as ReturnType<typeof vi.fn>
  }

  it.each([true, false])('stores the state, then goes on (frame reachable: %s)', async named => {
    const site = courseSite({ named })
    const replace = open(site)
    expect(replace).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(20)
    expect(site.stored.get(KEY)).toBe('the-state')
    expect(replace.mock.calls).toEqual([[AUTHORIZE]])
    // Canvas counts every write: no more once it has answered.
    await vi.advanceTimersByTimeAsync(5000)
    expect(site.received).toHaveLength(1)
    expect(replace).toHaveBeenCalledTimes(1)
  })

  it('never gives it to the course page, which keeps another store', async () => {
    const site = courseSite({ named: false, courseAnswers: true })
    open(site)
    await vi.advanceTimersByTimeAsync(20)
    expect(site.stored.get(KEY)).toBe('the-state')
    expect(site.parent.postMessage).not.toHaveBeenCalled()
  })

  it('what it stores is what the embed page takes back', async () => {
    const site = courseSite({ loadsAfter: 300 })
    open(site)
    await vi.advanceTimersByTimeAsync(1000)
    const taken = takeStoredState(TICKET, PLATFORM, site.win)
    await vi.advanceTimersByTimeAsync(20)
    expect(await taken).toBe('the-state')
  })

  it.each<[string, FakeOptions]>([
    ['nobody answers', { answer: () => null }],
    ['another origin answers', { from: 'https://evil.example' }],
  ])('goes on after a few seconds when %s', async (_label, options) => {
    const replace = open(courseSite(options))
    await vi.advanceTimersByTimeAsync(2999)
    expect(replace).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(replace).toHaveBeenCalledWith(AUTHORIZE)
  })

  it('goes on at once when the platform cannot store it', async () => {
    const replace = open(
      courseSite({
        answer: ({ message_id }) => ({ message_id, error: { code: 'storage_exhaustion' } }),
      })
    )
    await vi.advanceTimersByTimeAsync(20)
    expect(replace).toHaveBeenCalledWith(AUTHORIZE)
  })

  it('goes on at once without a storage frame or outside a frame', () => {
    expect(open(courseSite(), '')).toHaveBeenCalledWith(AUTHORIZE)
    const alone = courseSite()
    ;(alone.win as { parent: unknown }).parent = alone.win
    expect(open(alone)).toHaveBeenCalledWith(AUTHORIZE)
  })
})
