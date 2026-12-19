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

/** Run the script as if loaded by a <script> tag with these attributes. */
function runScript(attributes: Record<string, string> | null = { src: `${PURPLEX}/embed.js` }): void {
  let script: HTMLScriptElement | null = null
  if (attributes) {
    script = document.createElement('script')
    for (const [name, value] of Object.entries(attributes)) {
      script.setAttribute(name, value)
    }
  }
  Object.defineProperty(document, 'currentScript', { value: script, configurable: true })
  try {
    new Function(SCRIPT)()
  } finally {
    Object.defineProperty(document, 'currentScript', { value: null, configurable: true })
  }
}

function helperFlag(): { __purplexEmbedHelper?: boolean } {
  return window as unknown as { __purplexEmbedHelper?: boolean }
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

  it('keeps a height the host set on the iframe itself', () => {
    const styled = addFrame(`${PURPLEX}/embed/a/`)
    styled.frame.style.height = '480px'
    const attributed = addFrame(`${PURPLEX}/embed/b/`)
    attributed.frame.setAttribute('height', '400')
    post({ subject: 'lti.frameResize', message_id: '1', height: 560 }, styled.source, PURPLEX)
    post({ subject: 'lti.frameResize', message_id: '2', height: 560 }, attributed.source, PURPLEX)
    expect(styled.frame.style.height).toBe('480px')
    expect(attributed.frame.style.height).toBe('')
  })

  it('applies a later height to a frame it sized itself (the embed reloaded)', () => {
    const { frame, source } = addFrame(`${PURPLEX}/embed/abc/`)
    post({ subject: 'lti.frameResize', message_id: '1', height: 560 }, source, PURPLEX)
    post({ subject: 'lti.frameResize', message_id: '2', height: 700 }, source, PURPLEX)
    expect(frame.style.height).toBe('700px')
  })

  it('caps the height at 2000 px', () => {
    const { frame, source } = addFrame(`${PURPLEX}/embed/abc/`)
    post({ subject: 'lti.frameResize', message_id: '1', height: 99999 }, source, PURPLEX)
    expect(frame.style.height).toBe('2000px')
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

  it('ignores a third-party iframe whose src also contains /embed/', () => {
    const purplex = addFrame(`${PURPLEX}/embed/abc/`)
    const youtube = addFrame('https://www.youtube.com/embed/dQw4w9WgXcQ')
    let count = 0
    document.body.addEventListener('purplex:score', () => {
      count += 1
    })
    const msg = { subject: 'SPLICE.reportScoreAndState', message_id: '1', score: 1, score_token: 'x' }
    // From its own origin, which matches its own src: still not Purplex.
    post(msg, youtube.source, 'https://www.youtube.com')
    post({ subject: 'lti.frameResize', message_id: '2', height: 400 }, youtube.source, 'https://www.youtube.com')
    // Claiming the Purplex origin from the wrong frame does not help either.
    post(msg, youtube.source, PURPLEX)
    expect(count).toBe(0)
    expect(youtube.frame.style.height).toBe('')
    expect(purplex.frame.style.height).toBe('')
  })

  it('ignores a Purplex-origin iframe that is not an embed page', () => {
    const nested = addFrame(`${PURPLEX}/embed/abc/extra/`)
    const app = addFrame(`${PURPLEX}/problems/embed/abc/`)
    post({ subject: 'lti.frameResize', message_id: '1', height: 300 }, nested.source, PURPLEX)
    post({ subject: 'lti.frameResize', message_id: '1', height: 300 }, app.source, PURPLEX)
    expect(nested.frame.style.height).toBe('')
    expect(app.frame.style.height).toBe('')
  })

  it('accepts an embed path without a trailing slash', () => {
    const { frame, source } = addFrame(`${PURPLEX}/embed/abc`)
    post({ subject: 'lti.frameResize', message_id: '1', height: 300 }, source, PURPLEX)
    expect(frame.style.height).toBe('300px')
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

  // These two reset the include guard and run the script again, so they stay
  // last: the listener installed above keeps running alongside.
  it('does nothing when the Purplex origin is unknown', () => {
    delete helperFlag().__purplexEmbedHelper
    runScript(null)
    expect(helperFlag().__purplexEmbedHelper).toBeUndefined()
    runScript({})
    expect(helperFlag().__purplexEmbedHelper).toBeUndefined()
  })

  it('takes the Purplex origin from data-purplex-origin for a self-hosted copy', () => {
    const SELF_HOSTED = 'https://purplex.other'
    delete helperFlag().__purplexEmbedHelper
    runScript({ src: 'https://host.example/js/embed.js', 'data-purplex-origin': SELF_HOSTED })
    expect(helperFlag().__purplexEmbedHelper).toBe(true)
    const { frame, source } = addFrame(`${SELF_HOSTED}/embed/abc/`)
    const host = addFrame('https://host.example/embed/abc/')
    post({ subject: 'lti.frameResize', message_id: '1', height: 250 }, source, SELF_HOSTED)
    post({ subject: 'lti.frameResize', message_id: '1', height: 250 }, host.source, 'https://host.example')
    expect(frame.style.height).toBe('250px')
    expect(host.frame.style.height).toBe('')
  })
})
