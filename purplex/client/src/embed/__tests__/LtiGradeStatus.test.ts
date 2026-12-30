import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { testI18n } from '@/test/setup'
import embedMessages from '@/i18n/locales/en/embed.json'
import type { LtiGrade } from '../embedSession'
import LtiGradeStatus from '../LtiGradeStatus.vue'
import { POLL_DELAYS } from '../useLtiGrade'

testI18n.global.mergeLocaleMessage('en', embedMessages)

type State = LtiGrade['state']

/** Answers in order; the last one repeats. An Error is a failed request. */
function answers(...given: ([State, (number | null)?] | Error)[]) {
  return vi.fn((): Promise<LtiGrade> => {
    const answer = given.length > 1 ? given.shift()! : given[0]
    return answer instanceof Error
      ? Promise.reject(answer)
      : Promise.resolve({ state: answer[0], score: answer[1] ?? null })
  })
}

async function mountStatus(fetchGrade: () => Promise<LtiGrade>) {
  const wrapper = mount(LtiGradeStatus, { props: { fetchGrade, graded: 0 } })
  await flushPromises()
  return wrapper
}

const total = POLL_DELAYS.reduce((sum, wait) => sum + wait, 0)

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

describe('LtiGradeStatus', () => {
  it.each<[State, number | null, string]>([
    ['preview', null, 'Preview: no score is sent to your course site.'],
    [
      'unavailable',
      null,
      'This page is not linked to a grade, so no score is sent to your course site.',
    ],
    ['sent', 50, 'Your course site has your best score so far: 50%.'],
    ['sent', 0, 'Your course site has your best score so far: 0%.'],
    [
      'retrying',
      null,
      'Your score has not reached your course site yet. It will be sent again automatically.',
    ],
    [
      'failed',
      null,
      'Your course site did not accept your score. Your work is saved here; tell your instructor.',
    ],
  ])('says it in one line: %s', async (state, score, text) => {
    const fetchGrade = answers([state, score])
    const wrapper = await mountStatus(fetchGrade)
    expect(wrapper.find('[role="status"]').text()).toBe(text)
    expect(wrapper.classes('is-warning')).toBe(state === 'failed')
    // Settled: nothing more to ask.
    await vi.advanceTimersByTimeAsync(total * 2)
    expect(fetchGrade).toHaveBeenCalledTimes(1)
  })

  it('says nothing before anything was graded', async () => {
    const wrapper = await mountStatus(answers(['none']))
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
  })

  it('asks again while the grade is on its way', async () => {
    const wrapper = await mountStatus(answers(['sending'], ['sending'], ['sent', 100]))
    expect(wrapper.text()).toBe('Sending your score to your course site...')
    await vi.advanceTimersByTimeAsync(POLL_DELAYS[0])
    expect(wrapper.text()).toBe('Sending your score to your course site...')
    await vi.advanceTimersByTimeAsync(POLL_DELAYS[1])
    expect(wrapper.text()).toBe('Your course site has your best score so far: 100%.')
  })

  it('stops asking after a while, and says it will be sent', async () => {
    const fetchGrade = answers(['sending'])
    const wrapper = await mountStatus(fetchGrade)
    await vi.advanceTimersByTimeAsync(total)
    expect(fetchGrade).toHaveBeenCalledTimes(POLL_DELAYS.length + 1)
    expect(wrapper.text()).toContain('It will be sent again automatically.')
    await vi.advanceTimersByTimeAsync(total * 2)
    expect(fetchGrade).toHaveBeenCalledTimes(POLL_DELAYS.length + 1)
  })

  it('gets over a request that fails', async () => {
    const wrapper = await mountStatus(answers(new Error('offline'), ['sent', 100]))
    expect(wrapper.text()).toBe('')
    await vi.advanceTimersByTimeAsync(POLL_DELAYS[0])
    expect(wrapper.text()).toContain('100%')
  })

  it('asks again after another graded submission', async () => {
    const fetchGrade = answers(['sent', 50], ['sending', 50], ['sent', 100])
    const wrapper = await mountStatus(fetchGrade)
    await wrapper.setProps({ graded: 1 })
    await flushPromises()
    expect(wrapper.text()).toBe('Sending your score to your course site...')
    await vi.advanceTimersByTimeAsync(POLL_DELAYS[0])
    expect(wrapper.text()).toContain('100%')
  })

  it('ignores an answer from before the latest submission', async () => {
    let answerFirst: (grade: LtiGrade) => void = () => {}
    const fetchGrade = vi
      .fn<() => Promise<LtiGrade>>()
      .mockReturnValueOnce(new Promise(resolve => (answerFirst = resolve)))
      .mockResolvedValue({ state: 'sent', score: 100 })
    const wrapper = await mountStatus(fetchGrade)
    await wrapper.setProps({ graded: 1 })
    await flushPromises()
    answerFirst({ state: 'none', score: null })
    await flushPromises()
    expect(wrapper.text()).toContain('100%')
  })

  it('asks nothing once it is gone', async () => {
    const fetchGrade = answers(['sending'])
    const wrapper = await mountStatus(fetchGrade)
    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(total)
    expect(fetchGrade).toHaveBeenCalledTimes(1)
  })
})
