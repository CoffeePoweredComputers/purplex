/**
 * The browser side of the pl-purplex PrairieLearn element
 * (integrations/prairielearn/example-course/elements/pl-purplex/), run on a
 * page shaped like PrairieLearn's: what it says and does after a score
 * arrives. The real page is covered by e2e/prairielearn/.
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const SCRIPT = readFileSync(
  resolve(
    __dirname,
    '../../../../../integrations/prairielearn/example-course/elements/pl-purplex/pl-purplex.js'
  ),
  'utf8'
)
const FRAME_WINDOW = {}
const ORIGIN = 'https://purplex.example.edu'
const NOT_RECORDED =
  'This result is not recorded in PrairieLearn. Submit again in the frame to record it.'

const token = (submission: string) => `pxs1.${btoa(JSON.stringify({ submission })).replace(/=+$/, '')}.mac`
const text = (selector: string) => document.querySelector(selector)?.textContent?.trim() ?? null
const notice = () => text('.pl-purplex-notice')
const button = (label: string) =>
  [...document.querySelectorAll<HTMLButtonElement>('.pl-purplex-notice button')].find(
    b => b.textContent === label
  )

let listeners: [string, EventListenerOrEventListenerObject][] = []
let requestSubmit: ReturnType<typeof vi.fn>

/** A question page, as rendered with `recorded` in PrairieLearn. */
function page(recorded?: { submission: string; percent?: number }, autoGrade = true) {
  document.body.innerHTML = `
    <form class="question-form">
      <div class="pl-purplex" data-origin="${ORIGIN}" data-launch="pxl1.a.b"
        ${autoGrade ? 'data-auto-grade="any"' : ''}
        ${recorded?.percent === undefined ? '' : `data-recorded-percent="${recorded.percent}"`}>
        <iframe class="pl-purplex-frame"></iframe>
        <input type="hidden" name="purplex" value="${recorded ? token(recorded.submission) : ''}">
        <p class="pl-purplex-status"></p>
      </div>
      <button name="__action" value="save"></button>
      <button name="__action" value="grade"></button>
    </form>`
  // happy-dom gives a frame without an address no window.
  Object.defineProperty(document.querySelector('iframe')!, 'contentWindow', { value: FRAME_WINDOW })
  Element.prototype.scrollIntoView = vi.fn()
  requestSubmit = vi.fn()
  document.querySelector('form')!.requestSubmit = requestSubmit as never
  new Function(SCRIPT)()
}

function fromFrame(data: object) {
  const message = new MessageEvent('message', { data, origin: ORIGIN })
  Object.defineProperty(message, 'source', { value: FRAME_WINDOW })
  window.dispatchEvent(message)
}
const score = (submission: string, value = 0.5) =>
  fromFrame({ subject: 'SPLICE.reportScoreAndState', score: value, score_token: token(submission) })
const event = (name: string, data: object = {}) => fromFrame({ subject: 'SPLICE.sendEvent', name, data })

/** PrairieLearn takes the submit and the page starts to unload. */
function leaves() {
  requestSubmit.mockImplementation(() => {
    document.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }))
    window.dispatchEvent(new Event('beforeunload'))
  })
}

beforeEach(() => {
  vi.useFakeTimers()
  sessionStorage.clear()
  listeners = []
  // The script never removes its listeners: a page has one script.
  const add = window.addEventListener.bind(window)
  vi.spyOn(window, 'addEventListener').mockImplementation((type: string, fn: never) => {
    listeners.push([type, fn])
    add(type, fn)
  })
})

afterEach(() => {
  listeners.forEach(([type, fn]) => window.removeEventListener(type, fn))
  vi.restoreAllMocks()
  vi.useRealTimers()
})

describe('pl-purplex: saving a score', () => {
  it('shows that it is saving for a second, then submits once', () => {
    page()
    leaves()
    score('s1')
    expect(text('.pl-purplex-saving')).toBe('Saving your score to PrairieLearn…')
    vi.advanceTimersByTime(999)
    expect(requestSubmit).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(requestSubmit).toHaveBeenCalledTimes(1)
  })

  it('with no answer, offers a reload and never sends the token again', () => {
    page()
    leaves()
    score('s1')
    vi.advanceTimersByTime(1000 + 29_999)
    expect(notice()).toBeNull()
    vi.advanceTimersByTime(1)
    expect(notice()).toContain('PrairieLearn has not answered. Your score may not be saved.')
    expect(document.querySelector('.pl-purplex-saving')).toBeNull()
    expect(button('Try again')).toBeUndefined()

    const reload = vi.spyOn(window.location, 'reload').mockImplementation(() => {})
    button('Reload to check')!.click()
    expect(reload).toHaveBeenCalledTimes(1)
    score('s1')
    vi.runAllTimers()
    expect(requestSubmit).toHaveBeenCalledTimes(1)
  })

  it('when the submit is cancelled, "Try again" sends it again', () => {
    page()
    score('s1')
    vi.advanceTimersByTime(6000)
    expect(notice()).toContain('Your score was not saved to PrairieLearn.')
    button('Try again')!.click()
    expect(notice()).toBeNull()
    vi.advanceTimersByTime(1000)
    expect(requestSubmit).toHaveBeenCalledTimes(2)
  })

  it('when the submit throws, fails once', () => {
    page()
    requestSubmit.mockImplementation(() => {
      throw new Error('no')
    })
    score('s1')
    vi.advanceTimersByTime(1000)
    expect(notice()).toContain('Your score was not saved')
    // Nothing is left to fail again over a later state of the page.
    const shown = document.querySelector('.pl-purplex-notice')
    vi.runAllTimers()
    expect(document.querySelector('.pl-purplex-notice')).toBe(shown)
  })

  it('a newer score replaces the failed one with its button', () => {
    page()
    score('s1', 0.5)
    vi.advanceTimersByTime(6000)
    expect(notice()).not.toBeNull()
    score('s2', 1)
    expect(notice()).toBeNull()
    expect(text('.pl-purplex-status')).toContain('100%')
  })
})

describe('pl-purplex: the page after a reload', () => {
  function comesBack(submission: string) {
    sessionStorage.setItem(
      'pl-purplex-return',
      JSON.stringify({ path: location.pathname.replace(/\/+$/, ''), at: Date.now(), submission })
    )
  }
  const highlighted = () => document.querySelector('iframe')!.className.includes('highlight')

  it('says the score is saved when PrairieLearn has it', () => {
    comesBack('s1')
    page({ submission: 's1', percent: 57 })
    expect(notice()).toBe('Saved to PrairieLearn: 57%.')
    event('loaded', { submission_id: 's1' })
    expect(notice()).toBe('Saved to PrairieLearn: 57%.')
    expect(highlighted()).toBe(true)
    event('submitted')
    expect([notice(), highlighted()]).toEqual([null, false])
  })

  it.each([
    ['nothing was recorded', undefined, true],
    ['another submission was recorded', { submission: 's0', percent: 100 }, true],
    ['it was saved but not graded', { submission: 's1' }, true],
    ['the student has not pressed Save & Grade', undefined, false],
  ])('says the shown result is not recorded: %s', (_label, recorded, autoGrade) => {
    comesBack('s1')
    page(recorded, autoGrade)
    expect(notice()).toBeNull()
    event('loaded', { submission_id: 's1' })
    expect(notice()).toBe(NOT_RECORDED)
    expect(highlighted()).toBe(false)
  })

  it('a result that is not the saved one takes "Saved" away', () => {
    comesBack('s1')
    page({ submission: 's1', percent: 57 })
    event('loaded', { submission_id: 's2' })
    expect(notice()).toBe(NOT_RECORDED)
    expect(highlighted()).toBe(false)
  })

  it.each([
    ['a recorded result', { submission: 's1', percent: 57 }, { submission_id: 's1' }],
    ['no earlier result', undefined, {}],
  ])('says nothing on a plain visit with %s', (_label, recorded, data) => {
    page(recorded)
    event('loaded', data)
    expect(notice()).toBeNull()
  })
})
