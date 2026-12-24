/**
 * The rule a student asks questions under: what is left now, and the sentence
 * that says so. Timed refills are worked out from the last server status and
 * the clock, so a countdown needs no requests.
 */
import type { ProbeConfig, ProbeStatus } from '../../types'

type Translate = (key: string, named?: Record<string, unknown>, plural?: number) => string

export interface ProbeBalance {
  /** Questions left; null when unlimited */
  remaining: number | null
  /** Seconds until one comes back; null when none is on its way */
  secondsToNext: number | null
}

/** Questions left `elapsedMs` after the server sent `status`. */
export function balanceAfter(status: ProbeStatus, elapsedMs: number): ProbeBalance {
  const next = status.seconds_to_next_probe
  const interval = status.refill_seconds
  if (status.mode !== 'timed' || status.remaining === null || !next || !interval) {
    return { remaining: status.remaining, secondsToNext: null }
  }
  const elapsed = Math.max(0, elapsedMs) / 1000
  const returned = elapsed < next ? 0 : 1 + Math.floor((elapsed - next) / interval)
  const cap = status.max_probes ?? status.remaining
  const remaining = Math.min(Math.max(cap, status.remaining), status.remaining + returned)
  if (remaining >= cap) {
    return { remaining, secondsToNext: null }
  }
  return { remaining, secondsToNext: Math.ceil(next + returned * interval - elapsed) }
}

/** 42 -> "0:42", 95 -> "1:35" */
export function formatCountdown(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

function formatInterval(seconds: number, t: Translate): string {
  return seconds >= 120 && seconds % 60 === 0
    ? t('problems.probe.rule.minutes', { count: seconds / 60 })
    : t('problems.probe.rule.seconds', { count: seconds })
}

/**
 * The rule in plain words, e.g. "5 questions; one comes back every 60 s (next
 * in 0:42)". Uses the status when loaded, else the settings that came with the
 * problem, so there is always a rule to show.
 */
export function describeRule(
  status: ProbeStatus | null,
  config: ProbeConfig,
  secondsToNext: number | null,
  t: Translate,
): string {
  const rules = status ?? config
  const count = rules.max_probes ?? 0
  if (rules.mode === 'timed') {
    const interval = formatInterval(rules.refill_seconds ?? 0, t)
    const rule = t('problems.probe.rule.timed', { count, interval }, count)
    return secondsToNext === null
      ? rule
      : t('problems.probe.rule.next', { rule, time: formatCountdown(secondsToNext) })
  }
  if (rules.mode === 'cooldown') {
    const attempts = rules.cooldown_attempts ?? 1
    const named = { count, attempts, refill: rules.cooldown_refill ?? 0 }
    return attempts === 1
      ? t('problems.probe.rule.cooldown', named, count)
      : t('problems.probe.rule.cooldownEvery', named, count)
  }
  return t('problems.probe.rule.unlimited')
}
