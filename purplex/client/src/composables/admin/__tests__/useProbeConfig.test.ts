import { beforeEach, describe, expect, it } from 'vitest'
import { PROBE_MODES, type ProbeConfig, type ProbeLimit, useProbeConfig } from '../useProbeConfig'
import { withSetup } from '@/test/setup'

describe('useProbeConfig', () => {
  let probe: ReturnType<typeof useProbeConfig>

  beforeEach(() => {
    probe = withSetup(() => useProbeConfig())
  })

  const shown = () => probe.limits.value.map(({ field }) => field)
  const errorOf = (field: ProbeLimit) =>
    probe.limits.value.find(limit => limit.field === field)?.error

  const DEFAULTS = {
    probe_mode: 'explore',
    max_probes: 10,
    refill_seconds: 60,
    cooldown_attempts: 3,
    cooldown_refill: 5,
    probe_first_reminder: false,
  }

  it('starts unlimited, with nothing to ask first', () => {
    expect(probe.config).toEqual(DEFAULTS)
    expect(probe.defaultQuestion.isBlank.value).toBe(true)
    expect(probe.getConfigForApi()).toEqual(DEFAULTS)
  })

  it('offers exactly the three modes, unlimited first', () => {
    expect(PROBE_MODES).toEqual(['explore', 'timed', 'cooldown'])
  })

  it.each([
    ['explore', []],
    ['timed', ['max_probes', 'refill_seconds']],
    ['cooldown', ['max_probes', 'cooldown_attempts', 'cooldown_refill']],
  ] as const)('%s uses the limits %j', (mode, fields) => {
    probe.setProbeMode(mode)
    expect(shown()).toEqual(fields)
  })

  it.each([
    ['timed', 'max_probes'],
    ['cooldown', 'max_probes'],
    ['cooldown', 'cooldown_attempts'],
    ['cooldown', 'cooldown_refill'],
  ] as const)('%s: %s is at least 1, and is kept as typed', (mode, field) => {
    probe.setProbeMode(mode)
    for (const value of [0, -5, NaN]) {
      probe.setLimit(field, value)
      expect(errorOf(field)).toBe('At least 1.')
      expect(probe.config[field]).toBe(value)
    }
    // The API has no upper bound, so neither has the editor
    for (const value of [1, 5000]) {
      probe.setLimit(field, value)
      expect(errorOf(field)).toBeNull()
    }
    probe.setLimit(field, 3.9)
    expect(probe.config[field]).toBe(3)
  })

  it.each([
    [9, false],
    [10, true],
    [1800, true],
    [1801, false],
    [NaN, false], // the field was emptied
  ])('one comes back after %s seconds: valid %s', (seconds, valid) => {
    probe.setProbeMode('timed')
    probe.setLimit('refill_seconds', seconds)
    expect(errorOf('refill_seconds')).toBe(valid ? null : 'Between 10 and 1800.')
  })

  it('a limit of another mode does not matter', () => {
    probe.setLimit('max_probes', 0)
    expect(probe.limits.value).toEqual([])
  })

  it.each([
    ['timed', 'max_probes', 'explore'],
    ['timed', 'refill_seconds', 'cooldown'],
    ['cooldown', 'cooldown_attempts', 'timed'],
    ['cooldown', 'cooldown_refill', 'timed'],
  ] as const)('%s: an emptied %s is not sent once the mode is %s', (mode, field, next) => {
    const stored = {
      ...DEFAULTS, probe_mode: mode,
      max_probes: 4, refill_seconds: 90, cooldown_attempts: 2, cooldown_refill: 6,
    }
    probe.loadConfig(stored)
    probe.setLimit(field, NaN)
    probe.setProbeMode(next)
    expect(probe.getConfigForApi()).toEqual({ ...stored, probe_mode: next })
    // Back in its mode the field is still empty, for the author to fill in
    probe.setProbeMode(mode)
    expect(errorOf(field)).not.toBeNull()
  })

  it('a limit that was saved is the one kept from then on', () => {
    probe.loadConfig({ probe_mode: 'timed', max_probes: 4 })
    probe.setLimit('max_probes', 8)
    probe.markSaved()
    probe.setLimit('max_probes', NaN)
    probe.setProbeMode('explore')
    expect(probe.getConfigForApi().max_probes).toBe(8)
  })

  describe('loadConfig', () => {
    it('loads every setting', () => {
      const config: Omit<ProbeConfig, 'default_probe'> = {
        probe_mode: 'cooldown',
        max_probes: 15,
        refill_seconds: 90,
        cooldown_attempts: 5,
        cooldown_refill: 8,
        probe_first_reminder: true,
      }
      probe.loadConfig(config)
      expect(probe.getConfigForApi()).toEqual(config)
    })

    it('uses the defaults for what is missing', () => {
      probe.loadConfig({ probe_mode: 'timed', max_probes: 4 })
      expect(probe.config).toEqual({ ...DEFAULTS, probe_mode: 'timed', max_probes: 4 })
      probe.loadConfig(null)
      expect(probe.config).toEqual(DEFAULTS)
    })

    it('loads the removed "block" mode as unlimited', () => {
      probe.loadConfig({ probe_mode: 'block', max_probes: 4 })
      expect(probe.probeMode.value).toBe('explore')
      expect(probe.getConfigForApi().probe_mode).toBe('explore')
    })
  })

  it('sends the first question only when it changed', () => {
    const config = withSetup(() => useProbeConfig({ signature: () => 'def f(x: float) -> int' }))
    config.loadConfig({ probe_mode: 'explore', default_probe: { x: 2 } })
    expect(config.defaultQuestion.cells.value).toEqual(['2'])
    expect(config.getConfigForApi()).not.toHaveProperty('default_probe')
    config.defaultQuestion.setCell(0, '3')
    expect(config.getConfigForApi().default_probe).toEqual({ x: 3 })
    config.defaultQuestion.setCell(0, '')
    expect(config.getConfigForApi().default_probe).toBeNull()
    config.reset()
    expect(config.getConfigForApi()).toEqual(DEFAULTS)
  })
})
