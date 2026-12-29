/**
 * What the page says about the grade of an LTI embed.
 *
 * Purplex sends the grade to the course site by itself, from server to
 * server, a moment after a submission is graded. The page only asks how far
 * it is: when it loads, after every graded submission and, while the grade is
 * on its way, a few times more, each time after a longer wait.
 */
import { onBeforeUnmount, ref, type Ref } from 'vue'
import { log } from '@/utils/logger'
import type { LtiGrade } from './embedSession'

/** Waits between two questions while the grade is on its way, in ms. */
export const POLL_DELAYS = [1_000, 2_000, 4_000, 8_000, 15_000]

export function useLtiGrade(fetchGrade: () => Promise<LtiGrade>): {
  grade: Ref<LtiGrade | null>
  refresh: () => Promise<void>
} {
  const grade = ref<LtiGrade | null>(null)
  let timer: ReturnType<typeof setTimeout> | undefined
  // The latest refresh; an answer to an earlier one is out of date.
  let latest = 0

  async function ask(asked: number, waits: number[]): Promise<void> {
    let answer: LtiGrade | null = null
    try {
      answer = await fetchGrade()
    } catch (error) {
      log.warn('Embed: grade status unavailable', error)
    }
    if (asked !== latest) {
      return
    }
    grade.value = answer ?? grade.value
    if (answer && answer.state !== 'sending') {
      return
    }
    const [wait, ...rest] = waits
    if (wait !== undefined) {
      timer = setTimeout(() => void ask(asked, rest), wait)
    } else if (grade.value?.state === 'sending') {
      // Longer than sending takes. The server keeps at it.
      grade.value = { ...grade.value, state: 'retrying' }
    }
  }

  function stop(): void {
    latest += 1
    clearTimeout(timer)
  }

  function refresh(): Promise<void> {
    stop()
    return ask(latest, POLL_DELAYS)
  }

  onBeforeUnmount(stop)

  return { grade, refresh }
}
