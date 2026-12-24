import { beforeEach, describe, expect, it } from 'vitest'
import { PROBE_MODES, type ProbeConfig, type ProbeMode, useProbeConfig } from '../useProbeConfig'
import { ref } from 'vue'
import { withSetup } from '@/test/setup'

describe('useProbeConfig', () => {
  let probe: ReturnType<typeof useProbeConfig>

  beforeEach(() => {
    probe = withSetup(() => useProbeConfig())
  })

  describe('initial state', () => {
    it('should initialize with default values', () => {
      expect(probe.probeMode.value).toBe('explore')
      expect(probe.maxProbes.value).toBe(10)
      expect(probe.refillSeconds.value).toBe(60)
      expect(probe.cooldownAttempts.value).toBe(3)
      expect(probe.cooldownRefill.value).toBe(5)
      expect(probe.probeFirstReminder.value).toBe(false)
    })

    it('should show no limit fields for the unlimited default', () => {
      expect(probe.showMaxProbesField.value).toBe(false)
      expect(probe.showRefillSecondsField.value).toBe(false)
      expect(probe.showCooldownFields.value).toBe(false)
    })
  })

  describe('probe mode field visibility', () => {
    it('should show/hide fields based on probe mode - timed', () => {
      probe.setProbeMode('timed')

      expect(probe.showMaxProbesField.value).toBe(true)
      expect(probe.showRefillSecondsField.value).toBe(true)
      expect(probe.showCooldownFields.value).toBe(false)
    })

    it('should show/hide fields based on probe mode - cooldown', () => {
      probe.setProbeMode('cooldown')

      expect(probe.showMaxProbesField.value).toBe(true)
      expect(probe.showCooldownFields.value).toBe(true)
    })

    it('should show/hide fields based on probe mode - explore', () => {
      probe.setProbeMode('explore')

      expect(probe.showMaxProbesField.value).toBe(false)
      expect(probe.showCooldownFields.value).toBe(false)
    })
  })

  describe('validate', () => {
    it('should validate based on probe mode - timed with invalid max probes', () => {
      probe.setProbeMode('timed')
      probe.loadConfig({ ...probe.config, max_probes: 0 })

      const result = probe.validate()

      expect(result.valid).toBe(false)
      expect(result.errors).toContain('Questions must be at least 1')
    })

    it('should validate cooldown mode - require valid cooldown values', () => {
      probe.setProbeMode('cooldown')
      probe.loadConfig({
        ...probe.config,
        probe_mode: 'cooldown',
        cooldown_attempts: 0,
        cooldown_refill: 0,
      })

      const result = probe.validate()

      expect(result.valid).toBe(false)
      expect(result.errors).toContain('Submissions to refill must be at least 1')
      expect(result.errors).toContain('Questions per refill must be at least 1')
    })

    it('should not require maxProbes in explore mode', () => {
      probe.setProbeMode('explore')
      probe.loadConfig({
        ...probe.config,
        probe_mode: 'explore',
        max_probes: 0, // Would be invalid in other modes
      })

      const result = probe.validate()

      expect(result.valid).toBe(true)
      expect(result.errors).toHaveLength(0)
    })

    it('should pass validation with valid timed mode config', () => {
      probe.setProbeMode('timed')
      probe.setMaxProbes(5)

      const result = probe.validate()

      expect(result.valid).toBe(true)
      expect(result.errors).toHaveLength(0)
    })

    it('should pass validation with valid cooldown mode config', () => {
      probe.setProbeMode('cooldown')
      probe.setMaxProbes(10)
      probe.setCooldownAttempts(3)
      probe.setCooldownRefill(5)

      const result = probe.validate()

      expect(result.valid).toBe(true)
      expect(result.errors).toHaveLength(0)
    })
  })

  describe('loadConfig', () => {
    it('should load all config values', () => {
      const config: ProbeConfig = {
        probe_mode: 'cooldown',
        max_probes: 15,
        refill_seconds: 90,
        cooldown_attempts: 5,
        cooldown_refill: 8,
        probe_first_reminder: true,
        default_probe: null,
      }

      probe.loadConfig(config)

      expect(probe.probeMode.value).toBe('cooldown')
      expect(probe.maxProbes.value).toBe(15)
      expect(probe.cooldownAttempts.value).toBe(5)
      expect(probe.cooldownRefill.value).toBe(8)
      expect(probe.refillSeconds.value).toBe(90)
      expect(probe.probeFirstReminder.value).toBe(true)
    })

    it('should handle null config gracefully', () => {
      probe.setProbeMode('cooldown')
      probe.setMaxProbes(20)

      probe.loadConfig(null)

      // Should reset to defaults
      expect(probe.probeMode.value).toBe('explore')
      expect(probe.maxProbes.value).toBe(10)
    })

    it('should use defaults for missing fields', () => {
      const partialConfig = {
        probe_mode: 'explore' as ProbeMode,
      } as Partial<ProbeConfig>

      probe.loadConfig(partialConfig)

      expect(probe.probeMode.value).toBe('explore')
      expect(probe.maxProbes.value).toBe(10) // Default
      expect(probe.cooldownAttempts.value).toBe(3) // Default
    })
  })

  describe('setters', () => {
    it('should set probe mode', () => {
      probe.setProbeMode('explore')
      expect(probe.probeMode.value).toBe('explore')

      probe.setProbeMode('cooldown')
      expect(probe.probeMode.value).toBe('cooldown')
    })

    it('should set max probes with minimum of 1', () => {
      probe.setMaxProbes(5)
      expect(probe.maxProbes.value).toBe(5)

      probe.setMaxProbes(0)
      expect(probe.maxProbes.value).toBe(1)

      probe.setMaxProbes(-5)
      expect(probe.maxProbes.value).toBe(1)
    })

    it('should set cooldown attempts with minimum of 1', () => {
      probe.setCooldownAttempts(5)
      expect(probe.cooldownAttempts.value).toBe(5)

      probe.setCooldownAttempts(0)
      expect(probe.cooldownAttempts.value).toBe(1)
    })

    it('should set cooldown refill with minimum of 1', () => {
      probe.setCooldownRefill(10)
      expect(probe.cooldownRefill.value).toBe(10)

      probe.setCooldownRefill(0)
      expect(probe.cooldownRefill.value).toBe(1)
    })

    it('should floor decimal values', () => {
      probe.setMaxProbes(5.7)
      expect(probe.maxProbes.value).toBe(5)

      probe.setCooldownAttempts(3.9)
      expect(probe.cooldownAttempts.value).toBe(3)
    })
  })

  describe('getConfigForApi', () => {
    it('should return current config state', () => {
      probe.setProbeMode('cooldown')
      probe.setMaxProbes(20)
      probe.setCooldownAttempts(4)
      probe.setCooldownRefill(6)

      const config = probe.getConfigForApi()

      expect(config).toEqual({
        probe_mode: 'cooldown',
        max_probes: 20,
        refill_seconds: 60,
        cooldown_attempts: 4,
        cooldown_refill: 6,
        probe_first_reminder: false,
        default_probe: null,
      })
    })
  })

  describe('default question', () => {
    const SIGNATURE = 'def f(xs: list[int], label: str, on: bool) -> str:'
    const VALUE = { xs: [1, 2], label: 'a, "b"', on: true }
    const make = (language: string | null, signature = SIGNATURE) =>
      withSetup(() => useProbeConfig({ signature: () => signature, language: () => language }))

    it.each<[string | null, string]>([
      [null, String.raw`[1, 2], "a, \"b\"", True`],
      ['java', String.raw`{1, 2}, "a, \"b\"", true`],
      ['c', String.raw`{1, 2}, "a, \"b\"", true`],
    ])('shows a stored question in %s and saves the same values', (language, text) => {
      const config = make(language)
      config.loadConfig({ probe_mode: 'explore', default_probe: VALUE })
      expect(config.defaultProbeText.value).toBe(text)
      expect(config.functionName.value).toBe('f')
      expect(config.validate().valid).toBe(true)
      expect(config.getConfigForApi().default_probe).toEqual(VALUE)
    })

    it('is null when empty, also after clearing a stored one', () => {
      const config = make(null)
      config.loadConfig({ probe_mode: 'explore', default_probe: VALUE })
      config.setDefaultProbeText('  ')
      expect(config.validate().valid).toBe(true)
      expect(config.getConfigForApi().default_probe).toBeNull()
    })

    it.each<[string, Record<string, unknown>, string]>([
      ['def f(v: list[float]) -> int', { v: [1e16, 0.5] }, '[1e+16, 0.5]'],
      ['def f(v: dict[bool, int]) -> int', { v: { true: 1 } }, '{True: 1}'],
    ])('shows and saves back a stored value of %s', (signature, value, text) => {
      const config = make(null, signature)
      config.loadConfig({ probe_mode: 'explore', default_probe: value })
      expect(config.defaultProbeText.value).toBe(text)
      expect(config.keepsSavedDefault.value).toBe(false)
      expect(config.getConfigForApi().default_probe).toEqual(value)
    })

    it('leaves out a stored value it cannot show, until the author types', () => {
      const config = make(null, 'def f(x: int) -> int')
      // JavaScript has already rounded it, so sending it back would change it
      config.loadConfig({ probe_mode: 'explore', default_probe: { x: 2 ** 60 } })
      expect(config.keepsSavedDefault.value).toBe(true)
      expect(config.validate().valid).toBe(true)
      expect(config.getConfigForApi()).not.toHaveProperty('default_probe')

      config.setDefaultProbeText('5')
      expect(config.keepsSavedDefault.value).toBe(false)
      expect(config.getConfigForApi().default_probe).toEqual({ x: 5 })
      config.setDefaultProbeText('')
      expect(config.getConfigForApi().default_probe).toBeNull()

      config.loadConfig({ probe_mode: 'explore', default_probe: { x: 2 ** 60 } })
      config.reset()
      expect(config.keepsSavedDefault.value).toBe(false)
    })

    it.each<[string, string | null, string, string]>([
      ['a missing argument', null, '[1, 2], "a"', 'on'],
      ['too many arguments', null, '[1], "a", True, 4', 'Too many arguments for f'],
      ['a wrong type in Python', null, '["a"], "a", True', 'xs: '],
      ['a wrong type in Java', 'java', '{1.5}, "a", true', 'xs: '],
      ['a wrong type in C', 'c', '{1}, "a", 1', 'on: '],
      ['an int over 32 bits in Java', 'java', '{2147483648}, "a", true', '2147483647'],
    ])('refuses %s', (_name, language, text, message) => {
      const config = make(language)
      config.setDefaultProbeText(text)
      expect(config.validate().valid).toBe(false)
      expect(config.defaultProbeError.value).toContain(message)
      expect(config.validationError.value).toBe(config.defaultProbeError.value)
    })

    it('is checked again when the signature changes', () => {
      const signature = ref('def f(x: int) -> int')
      const config = withSetup(() => useProbeConfig({ signature: () => signature.value }))
      config.setDefaultProbeText('5')
      expect(config.validate().valid).toBe(true)
      signature.value = 'def f(x: int, y: int) -> int'
      expect(config.validate().valid).toBe(false)
    })
  })

  describe('validationError computed', () => {
    it('should return error message for invalid max probes in timed mode', () => {
      probe.setProbeMode('timed')
      probe.loadConfig({ ...probe.config, max_probes: 0 })

      expect(probe.validationError.value).toBe('Questions must be at least 1')
    })

    it('should return error for invalid cooldown attempts', () => {
      probe.setProbeMode('cooldown')
      probe.loadConfig({
        ...probe.config,
        probe_mode: 'cooldown',
        cooldown_attempts: 0,
      })

      expect(probe.validationError.value).toBe('Submissions to refill must be at least 1')
    })

    it('should return null when config is valid', () => {
      probe.setProbeMode('timed')
      probe.setMaxProbes(5)

      expect(probe.validationError.value).toBe(null)
    })
  })

  describe('timed refill bounds', () => {
    it.each([
      [9, false],
      [10, true],
      [1800, true],
      [1801, false],
      [NaN, false], // the field was emptied
    ])('%s seconds: valid %s', (seconds, valid) => {
      probe.setProbeMode('timed')
      probe.setRefillSeconds(seconds)
      expect(probe.validate().valid).toBe(valid)
      expect(probe.validationError.value).toBe(
        valid ? null : 'Seconds until one comes back must be between 10 and 1800'
      )
    })

    it('does not matter in the other modes', () => {
      probe.setRefillSeconds(5)
      for (const mode of ['explore', 'cooldown'] as const) {
        probe.setProbeMode(mode)
        expect(probe.validate().valid).toBe(true)
      }
    })
  })

  it('loads the removed "block" mode as unlimited', () => {
    probe.loadConfig({ probe_mode: 'block', max_probes: 4 })
    expect(probe.probeMode.value).toBe('explore')
    expect(probe.getConfigForApi().probe_mode).toBe('explore')
  })

  it('offers exactly the three modes, unlimited first', () => {
    expect(PROBE_MODES.map(mode => mode.value)).toEqual(['explore', 'timed', 'cooldown'])
  })

  describe('reset', () => {
    it('should reset to defaults', () => {
      probe.setProbeMode('explore')
      probe.setMaxProbes(50)
      probe.setCooldownAttempts(10)
      probe.setCooldownRefill(15)

      probe.reset()

      expect(probe.probeMode.value).toBe('explore')
      expect(probe.maxProbes.value).toBe(10)
      expect(probe.cooldownAttempts.value).toBe(3)
      expect(probe.cooldownRefill.value).toBe(5)
    })
  })
})
