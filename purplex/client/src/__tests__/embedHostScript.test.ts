/**
 * Tests for public/embed.js, the optional host-page helper.
 *
 * The script is loaded as plain text and run in the happy-dom window, the way
 * a host page would run it. Iframes get no src load here; their contentWindow
 * is replaced by a stand-in object that serves as event.source.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import * as fs from 'fs'
import * as path from 'path'

const SCRIPT = fs.readFileSync(path.resolve(__dirname, '../../public/embed.js'), 'utf-8')
const PURPLEX = 'https://purplex.example'

function runScript(): void {
  new Function(SCRIPT)()
}

function addFrame(src: string): { frame: HTMLIFrameElement; source: object } {
  const frame = document.createElement('iframe')
  const source = {}
  // Real src attribute for the selector; the properties are stand-ins so no
  // page is loaded and event.source can be matched.
  frame.setAttribute('src', src)
  Object.defineProperty(frame, 'src', { value: src })
  Object.defineProperty(frame, 'contentWindow', { value: source })
  document.body.appendChild(frame)
  return { frame, source }
}

function post(data: unknown, source: object | null, origin: string): void {
  const event = new Event('message')
  Object.defineProperties(event, {
    data: { value: data },
    source: { value: source },
    origin: { value: origin },
  })
  window.dispatchEvent(event)
}

describe('embed.js', () => {
  beforeAll(() => {
    // Never fetch iframe pages in this test.
    const happyDOM = (window as unknown as {
      happyDOM?: { settings: { disableIframePageLoading: boolean } }
    }).happyDOM
    if (happyDOM) {
      happyDOM.settings.disableIframePageLoading = true
    }
    // Load once for the whole file, as a host page would.
    runScript()
  })

  beforeEach(() => {
    document.body.innerHTML = ''
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('resizes the iframe that sent lti.frameResize from its own origin', () => {
    const { frame, source } = addFrame(`${PURPLEX}/embed/abc/`)
    post({ subject: 'lti.frameResize', message_id: '1', height: 512.2 }, source, PURPLEX)
    expect(frame.style.height).toBe('513px')
  })

  it('ignores a message whose origin differs from the iframe src origin', () => {
    const { frame, source } = addFrame(`${PURPLEX}/embed/abc/`)
    post({ subject: 'lti.frameResize', message_id: '1', height: 512 }, source, 'https://evil.example')
    expect(frame.style.height).toBe('')
  })

  it('ignores messages whose source is not a Purplex iframe', () => {
    const { frame } = addFrame(`${PURPLEX}/embed/abc/`)
    const other = addFrame(`${PURPLEX}/somewhere/else/`)
    post({ subject: 'lti.frameResize', message_id: '1', height: 512 }, other.source, PURPLEX)
    post({ subject: 'lti.frameResize', message_id: '1', height: 512 }, {}, PURPLEX)
    post({ subject: 'lti.frameResize', message_id: '1', height: 512 }, null, PURPLEX)
    expect(frame.style.height).toBe('')
    expect(other.frame.style.height).toBe('')
  })

  it('resizes only the matching iframe when several are on the page', () => {
    const a = addFrame(`${PURPLEX}/embed/a/`)
    const b = addFrame(`${PURPLEX}/embed/b/`)
    post({ subject: 'lti.frameResize', message_id: '1', height: 300 }, b.source, PURPLEX)
    expect(a.frame.style.height).toBe('')
    expect(b.frame.style.height).toBe('300px')
  })

  it('ignores invalid heights', () => {
    const { frame, source } = addFrame(`${PURPLEX}/embed/abc/`)
    post({ subject: 'lti.frameResize', message_id: '1', height: 'tall' }, source, PURPLEX)
    post({ subject: 'lti.frameResize', message_id: '2', height: -5 }, source, PURPLEX)
    expect(frame.style.height).toBe('')
  })

  it('re-dispatches a score as a bubbling purplex:score event on the iframe', () => {
    const { frame, source } = addFrame(`${PURPLEX}/embed/abc/`)
    const seen: Array<{ target: EventTarget | null; detail: unknown }> = []
    document.body.addEventListener('purplex:score', (event) => {
      seen.push({ target: event.target, detail: (event as CustomEvent).detail })
    })

    post(
      {
        subject: 'SPLICE.reportScoreAndState',
        message_id: '1',
        score: 0.5,
        state: { status: 'partial' },
        score_token: 'signed.token',
      },
      source,
      PURPLEX,
    )
    post({ subject: 'SPLICE.reportScoreAndState', message_id: '2', score: 7 }, source, PURPLEX)

    expect(seen).toHaveLength(2)
    expect(seen[0].target).toBe(frame)
    expect(seen[0].detail).toEqual({
      score: 0.5,
      state: { status: 'partial' },
      score_token: 'signed.token',
    })
    expect(seen[1].detail).toEqual({ score: 1, state: {} })
  })

  it('dispatches no score event for a foreign origin or a non-numeric score', () => {
    const { frame, source } = addFrame(`${PURPLEX}/embed/abc/`)
    let count = 0
    frame.addEventListener('purplex:score', () => {
      count += 1
    })
    const msg = { subject: 'SPLICE.reportScoreAndState', message_id: '1', score: 1 }
    post(msg, source, 'https://evil.example')
    post({ ...msg, score: 'full' }, source, PURPLEX)
    expect(count).toBe(0)
  })

  it('is safe to include twice', () => {
    runScript()
    const { frame, source } = addFrame(`${PURPLEX}/embed/abc/`)
    let count = 0
    frame.addEventListener('purplex:score', () => {
      count += 1
    })
    post({ subject: 'SPLICE.reportScoreAndState', message_id: '1', score: 1 }, source, PURPLEX)
    expect(count).toBe(1)
  })
})
