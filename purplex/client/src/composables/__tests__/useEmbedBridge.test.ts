import { describe, expect, it, vi } from 'vitest'
import { effectScope } from 'vue'
import {
  LTI_FRAME_RESIZE,
  MAX_LAUNCH_CHARS,
  normaliseScore,
  PURPLEX_LAUNCH,
  SPLICE_GET_STATE,
  SPLICE_GET_STATE_RESPONSE,
  SPLICE_REPORT_SCORE_AND_STATE,
  SPLICE_SEND_EVENT,
  useEmbedBridge,
} from '../useEmbedBridge'

type Posted = { subject: string; message_id: string } & Record<string, unknown>

interface FakeFrame {
  win: Window
  parent: { postMessage: ReturnType<typeof vi.fn> }
  posted: () => Posted[]
  deliver: (data: unknown, source?: unknown) => void
}

let idCounter = 0

/** A fake iframe window whose parent records every postMessage. */
function makeFramedWindow(framed = true): FakeFrame {
  const target = new EventTarget()
  const parent = { postMessage: vi.fn() }
  const win = Object.assign(target, {
    crypto: { randomUUID: () => `id-${++idCounter}` },
  }) as unknown as Window & { parent: unknown }
  ;(win as { parent: unknown }).parent = framed ? parent : win
  return {
    win,
    parent,
    posted: () => parent.postMessage.mock.calls.map((call) => call[0] as Posted),
    deliver: (data, source = parent) => {
      const event = new Event('message')
      Object.defineProperties(event, {
        data: { value: data },
        source: { value: source },
        origin: { value: 'https://host.example' },
      })
      target.dispatchEvent(event)
    },
  }
}

describe('normaliseScore', () => {
  it('divides earned by possible', () => {
    expect(normaliseScore(3, 4)).toBe(0.75)
    expect(normaliseScore(100, 100)).toBe(1)
    expect(normaliseScore(0, 5)).toBe(0)
  })

  it('clamps to 0..1', () => {
    expect(normaliseScore(7, 4)).toBe(1)
    expect(normaliseScore(-2, 4)).toBe(0)
  })

  it('returns 0 for non-finite input or a non-positive maximum', () => {
    expect(normaliseScore(1, 0)).toBe(0)
    expect(normaliseScore(1, -3)).toBe(0)
    expect(normaliseScore(Number.NaN, 4)).toBe(0)
    expect(normaliseScore(1, Number.POSITIVE_INFINITY)).toBe(0)
    expect(normaliseScore(Number.POSITIVE_INFINITY, 4)).toBe(0)
  })
})

describe('useEmbedBridge', () => {
  it('sends SPLICE.getState on start and does not block on it', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })

    const [first] = frame.posted()
    expect(first.subject).toBe(SPLICE_GET_STATE)
    expect(typeof first.message_id).toBe('string')
    expect(frame.parent.postMessage).toHaveBeenCalledWith(first, '*')

    // No reply has come: everything else still goes out immediately.
    expect(bridge.hostState.value).toBeNull()
    bridge.sendEvent('loaded')
    bridge.reportScore(1, 2)
    expect(frame.posted().map((m) => m.subject)).toEqual([
      SPLICE_GET_STATE,
      SPLICE_SEND_EVENT,
      SPLICE_REPORT_SCORE_AND_STATE,
    ])
  })

  it('accepts a getState reply only when message_id matches', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    const requestId = frame.posted()[0].message_id

    frame.deliver({ subject: SPLICE_GET_STATE_RESPONSE, message_id: 'other', state: { a: 1 } })
    expect(bridge.hostState.value).toBeNull()

    frame.deliver({ subject: SPLICE_GET_STATE_RESPONSE, message_id: requestId, state: { a: 2 } })
    expect(bridge.hostState.value).toEqual({ a: 2 })

    // A second reply with the same id is ignored: the request is settled.
    frame.deliver({ subject: SPLICE_GET_STATE_RESPONSE, message_id: requestId, state: { a: 3 } })
    expect(bridge.hostState.value).toEqual({ a: 2 })
  })

  it('treats an error reply as no state', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    const requestId = frame.posted()[0].message_id
    frame.deliver({
      subject: SPLICE_GET_STATE_RESPONSE,
      message_id: requestId,
      state: { a: 1 },
      error: { code: 'x' },
    })
    expect(bridge.hostState.value).toBeNull()
  })

  it('keeps a state the host hands back as a JSON string, and null as no state', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    const requestId = frame.posted()[0].message_id
    frame.deliver({ subject: SPLICE_GET_STATE_RESPONSE, message_id: requestId, state: '{"a":1}' })
    expect(bridge.hostState.value).toBe('{"a":1}')

    const other = makeFramedWindow()
    const empty = useEmbedBridge({ win: other.win })
    other.deliver({
      subject: SPLICE_GET_STATE_RESPONSE,
      message_id: other.posted()[0].message_id,
      state: null,
      user_id: 'someone',
    })
    expect(empty.hostState.value).toBeNull()
  })

  it('ignores messages from sources other than window.parent', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    const requestId = frame.posted()[0].message_id
    const reply = { subject: SPLICE_GET_STATE_RESPONSE, message_id: requestId, state: { a: 1 } }

    frame.deliver(reply, { postMessage: vi.fn() })
    frame.deliver(reply, null)
    expect(bridge.hostState.value).toBeNull()

    frame.deliver(reply)
    expect(bridge.hostState.value).toEqual({ a: 1 })
  })

  it('ignores malformed messages from the parent', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    frame.deliver('SPLICE.getState.response')
    frame.deliver(null)
    frame.deliver({ subject: 'something.else', message_id: frame.posted()[0].message_id })
    expect(bridge.hostState.value).toBeNull()
  })

  it('reports a normalised, clamped score with the state', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })

    bridge.reportScore(3, 4, { state: { status: 'partial', attempts: 2 } })
    bridge.reportScore(9, 4)
    bridge.reportScore(1, 0)

    const scores = frame.posted().filter((m) => m.subject === SPLICE_REPORT_SCORE_AND_STATE)
    expect(scores.map((m) => m.score)).toEqual([0.75, 1, 0])
    expect(scores[0].state).toEqual({ status: 'partial', attempts: 2 })
    expect(scores[1].state).toEqual({})
    expect('score_token' in scores[0]).toBe(false)
    expect(new Set(frame.posted().map((m) => m.message_id)).size).toBe(frame.posted().length)
  })

  it('adds score_token only when one is given', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    bridge.reportScore(1, 1, { scoreToken: 'signed.token' })
    const msg = frame.posted().find((m) => m.subject === SPLICE_REPORT_SCORE_AND_STATE)
    expect(msg?.score_token).toBe('signed.token')
    expect(msg?.score).toBe(1)
  })

  it('sends lifecycle events with name and data', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    bridge.sendEvent('graded', { passed: true })
    const msg = frame.posted().find((m) => m.subject === SPLICE_SEND_EVENT)
    expect(msg).toMatchObject({ name: 'graded', data: { passed: true } })
  })

  it('sends lti.frameResize once, with the requested height', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    const resizes = () => frame.posted().filter((m) => m.subject === LTI_FRAME_RESIZE)

    bridge.requestFrameHeight(559.2)
    expect(resizes().map((m) => m.height)).toEqual([560])

    // Never again, whatever is asked later.
    bridge.requestFrameHeight(800)
    expect(resizes()).toHaveLength(1)
  })

  it('growFrame asks only for more than was ever asked for', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    const heights = () =>
      frame.posted().filter((m) => m.subject === LTI_FRAME_RESIZE).map((m) => m.height)
    bridge.requestFrameHeight(560)
    bridge.growFrame(560)
    bridge.growFrame(694.4)
    bridge.growFrame(695)
    bridge.growFrame(600)
    bridge.growFrame(Number.NaN)
    expect(heights()).toEqual([560, 695])
  })

  it('ignores a height that is not a positive number', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    bridge.requestFrameHeight(0)
    bridge.requestFrameHeight(Number.NaN)
    expect(frame.posted().filter((m) => m.subject === LTI_FRAME_RESIZE)).toHaveLength(0)
    bridge.requestFrameHeight(480)
    expect(frame.posted().filter((m) => m.subject === LTI_FRAME_RESIZE)).toHaveLength(1)
  })

  it('sends nothing after dispose', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    bridge.dispose()

    const before = frame.posted().length
    bridge.reportScore(1, 1)
    bridge.sendEvent('loaded')
    bridge.requestFrameHeight(560)
    expect(frame.posted()).toHaveLength(before)
  })

  it('disposes with the effect scope', () => {
    const frame = makeFramedWindow()
    const scope = effectScope()
    const bridge = scope.run(() => useEmbedBridge({ win: frame.win }))!
    const requestId = frame.posted()[0].message_id
    scope.stop()
    frame.deliver({ subject: SPLICE_GET_STATE_RESPONSE, message_id: requestId, state: { a: 1 } })
    expect(bridge.hostState.value).toBeNull()
  })

  it('does nothing when the page is not framed', () => {
    const frame = makeFramedWindow(false)
    const bridge = useEmbedBridge({ win: frame.win })
    expect(bridge.framed).toBe(false)
    bridge.reportScore(1, 1)
    bridge.sendEvent('loaded')
    bridge.requestFrameHeight(560)
    expect(frame.parent.postMessage).not.toHaveBeenCalled()
  })

  it('survives a postMessage that throws', () => {
    const frame = makeFramedWindow()
    frame.parent.postMessage.mockImplementation(() => {
      throw new Error('DataCloneError')
    })
    const bridge = useEmbedBridge({ win: frame.win })
    expect(() => bridge.reportScore(1, 2)).not.toThrow()
  })
})

describe('useEmbedBridge: PrairieLearn launch', () => {
  it('ignores a launch unless asked to accept one', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win })
    frame.deliver({ subject: PURPLEX_LAUNCH, launch: 'pxl1.a.b' })
    expect(bridge.launch.value).toBeNull()
    bridge.reportScore(1, 1)
    expect(frame.parent.postMessage).toHaveBeenLastCalledWith(expect.anything(), '*')
  })

  it('keeps the first launch from the parent and then posts only to its origin', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win, acceptLaunch: true })
    // Before the launch: '*' (nothing secret yet).
    expect(frame.parent.postMessage).toHaveBeenLastCalledWith(expect.anything(), '*')

    frame.deliver({ subject: PURPLEX_LAUNCH, launch: 'pxl1.first.mac' })
    frame.deliver({ subject: PURPLEX_LAUNCH, launch: 'pxl1.second.mac' })
    expect(bridge.launch.value).toBe('pxl1.first.mac')

    bridge.reportScore(4, 5, { scoreToken: 'pxs1.tok.mac' })
    const [message, origin] = frame.parent.postMessage.mock.calls.at(-1) as [Posted, string]
    expect(origin).toBe('https://host.example')
    expect(message.subject).toBe(SPLICE_REPORT_SCORE_AND_STATE)
    expect(message.score).toBe(0.8)
    expect(message.score_token).toBe('pxs1.tok.mac')
  })

  it('takes a launch only from the parent window and only when well formed', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win, acceptLaunch: true })
    frame.deliver({ subject: PURPLEX_LAUNCH, launch: 'pxl1.x.y' }, {})
    frame.deliver({ subject: PURPLEX_LAUNCH, launch: 42 })
    frame.deliver({ subject: PURPLEX_LAUNCH, launch: '' })
    frame.deliver({ subject: PURPLEX_LAUNCH, launch: 'x'.repeat(MAX_LAUNCH_CHARS + 1) })
    frame.deliver({ subject: 'purplex.other', launch: 'pxl1.x.y' })
    expect(bridge.launch.value).toBeNull()
  })

  it('still answers getState while accepting a launch', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win, acceptLaunch: true })
    const [getState] = frame.posted()
    frame.deliver({ subject: PURPLEX_LAUNCH, launch: 'pxl1.x.y' })
    frame.deliver({
      subject: SPLICE_GET_STATE_RESPONSE,
      message_id: getState.message_id,
      state: { v: 1 },
    })
    expect(bridge.hostState.value).toEqual({ v: 1 })
  })
})

describe('useEmbedBridge: LTI platform', () => {
  it('sends lti.frameResize and nothing else', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win, splice: false })
    bridge.sendEvent('loaded')
    bridge.reportScore(1, 1)
    bridge.requestFrameHeight(600)
    bridge.growFrame(900)
    expect(frame.posted().map(({ subject, height }) => [subject, height])).toEqual([
      [LTI_FRAME_RESIZE, 600],
      [LTI_FRAME_RESIZE, 900],
    ])
  })

  it('listens for nothing', () => {
    const frame = makeFramedWindow()
    const bridge = useEmbedBridge({ win: frame.win, splice: false })
    frame.deliver({ subject: SPLICE_GET_STATE_RESPONSE, message_id: 'x', state: { a: 1 } })
    frame.deliver({ subject: PURPLEX_LAUNCH, launch: 'pxl1.a.b' })
    expect(bridge.hostState.value).toBeNull()
    expect(bridge.launch.value).toBeNull()
  })
})
