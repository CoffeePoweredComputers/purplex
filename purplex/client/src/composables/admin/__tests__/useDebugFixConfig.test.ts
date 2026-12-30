import { beforeEach, describe, expect, it } from 'vitest'
import { type BugHint, type DebugFixConfig, useDebugFixConfig } from '../useDebugFixConfig'
import { withSetup } from '@/test/setup'

describe('useDebugFixConfig', () => {
  let debugFix: ReturnType<typeof useDebugFixConfig>

  beforeEach(() => {
    debugFix = withSetup(() => useDebugFixConfig())
  })

  describe('initial state', () => {
    it('should initialize with empty values', () => {
      expect(debugFix.buggyCode.value).toBe('')
      expect(debugFix.bugHints.value).toHaveLength(0)
      expect(debugFix.hasBuggyCode.value).toBe(false)
    })
  })

  describe('loadConfig', () => {
    it('should load buggy code and hints', () => {
      const config: DebugFixConfig = {
        buggy_code: 'def broken():\n    return x + 1',
        bug_hints: [
          { level: 1, text: 'Check the variable name' },
          { level: 2, text: 'x is undefined' },
        ],
              }

      debugFix.loadConfig(config)

      expect(debugFix.buggyCode.value).toBe('def broken():\n    return x + 1')
      expect(debugFix.bugHints.value).toHaveLength(2)
      expect(debugFix.bugHints.value[0].level).toBe(1)
      expect(debugFix.bugHints.value[0].text).toBe('Check the variable name')
      expect(debugFix.hasBuggyCode.value).toBe(true)
    })

    it('should validate hint levels on load (1-3 range)', () => {
      const config: Partial<DebugFixConfig> = {
        buggy_code: 'def test(): pass',
        bug_hints: [
          { level: 0 as 1 | 2 | 3, text: 'Invalid low level' },
          { level: 5 as 1 | 2 | 3, text: 'Invalid high level' },
          { level: 2, text: 'Valid level' },
          { level: -1 as 1 | 2 | 3, text: 'Negative level' },
        ],
      }

      debugFix.loadConfig(config)

      // Invalid levels should be coerced to 1
      expect(debugFix.bugHints.value[0].level).toBe(1)
      expect(debugFix.bugHints.value[1].level).toBe(1) // 5 is out of range
      expect(debugFix.bugHints.value[2].level).toBe(2) // Valid
      expect(debugFix.bugHints.value[3].level).toBe(1) // -1 is out of range
    })

    it('should handle null config gracefully', () => {
      debugFix.setBuggyCode('some code')
      debugFix.loadConfig(null)

      expect(debugFix.buggyCode.value).toBe('')
      expect(debugFix.bugHints.value).toHaveLength(0)
    })

    it('should handle config with non-array bug_hints', () => {
      const config = {
        buggy_code: 'def test(): pass',
        bug_hints: null,
      } as unknown as Partial<DebugFixConfig>

      debugFix.loadConfig(config)

      expect(debugFix.bugHints.value).toHaveLength(0)
    })
  })

  describe('codesDiffer', () => {
    it('should detect code differences correctly', () => {
      debugFix.setBuggyCode('def broken(): return x')

      expect(debugFix.codesDiffer('def broken(): return y')).toBe(true)
      expect(debugFix.codesDiffer('def broken(): return x')).toBe(false)
    })

    it('should trim whitespace for comparison', () => {
      debugFix.setBuggyCode('  def test()  ')

      expect(debugFix.codesDiffer('def test()')).toBe(false)
      expect(debugFix.codesDiffer('  def test()  ')).toBe(false)
    })

    it('should handle empty reference solution', () => {
      debugFix.setBuggyCode('def test(): pass')

      expect(debugFix.codesDiffer('')).toBe(true)
      expect(debugFix.codesDiffer(null as unknown as string)).toBe(true)
    })
  })

  describe('sortHintsByLevel', () => {
    it('should sort hints by level', () => {
      debugFix.loadConfig({
        buggy_code: 'test',
        bug_hints: [
          { level: 3, text: 'Level 3 hint' },
          { level: 1, text: 'Level 1 hint' },
          { level: 2, text: 'Level 2 hint' },
        ],
              })

      debugFix.sortHintsByLevel()

      expect(debugFix.bugHints.value[0].level).toBe(1)
      expect(debugFix.bugHints.value[1].level).toBe(2)
      expect(debugFix.bugHints.value[2].level).toBe(3)
    })
  })

  describe('hint management', () => {
    it('should add an empty hint of the first level', () => {
      debugFix.addHint()

      expect(debugFix.bugHints.value).toEqual([{ level: 1, text: '' }])
    })

    it('should remove hints by index', () => {
      debugFix.loadConfig({
        bug_hints: [
          { level: 1, text: 'Hint 1' }, { level: 2, text: 'Hint 2' }, { level: 3, text: 'Hint 3' },
        ],
      })

      debugFix.removeHint(1)

      expect(debugFix.bugHints.value).toHaveLength(2)
      expect(debugFix.bugHints.value[0].text).toBe('Hint 1')
      expect(debugFix.bugHints.value[1].text).toBe('Hint 3')
    })

    it('should update hints', () => {
      debugFix.loadConfig({ bug_hints: [{ level: 1, text: 'Original' }] })

      debugFix.updateHint(0, { text: 'Updated' })
      expect(debugFix.bugHints.value[0].text).toBe('Updated')

      debugFix.updateHint(0, { level: 3 })
      expect(debugFix.bugHints.value[0].level).toBe(3)
    })
  })

  describe('getConfigForApi', () => {
    it('should return config with trimmed hint text once a hint was edited', () => {
      debugFix.setBuggyCode('def test(): pass')
      debugFix.loadConfig({
        buggy_code: 'def test(): pass',
        bug_hints: [
          { level: 1, text: '  Hint with spaces  ' },
        ],
              })
      debugFix.addHint()
      debugFix.updateHint(1, { text: ' second ' })

      const apiConfig = debugFix.getConfigForApi()

      expect(apiConfig.buggy_code).toBe('def test(): pass')
      expect(apiConfig.bug_hints).toEqual([
        { level: 1, text: 'Hint with spaces' },
        { level: 1, text: 'second' },
      ])
    })

    it('sends the stored hints as they are until one is edited', () => {
      const stored = [{ level: 2, text: ' spaced ', note: 'kept' }] as unknown as BugHint[]
      debugFix.loadConfig({ buggy_code: 'x', bug_hints: stored })

      expect(debugFix.hintsEdited.value).toBe(false)
      expect(debugFix.getConfigForApi().bug_hints).toEqual(stored)

      debugFix.updateHint(0, { level: 3 })
      expect(debugFix.hintsEdited.value).toBe(true)
      expect(debugFix.getConfigForApi().bug_hints).toEqual([{ level: 3, text: 'spaced' }])
    })
  })

  describe('reset', () => {
    it('should reset to initial state', () => {
      debugFix.loadConfig({
        buggy_code: 'def test(): pass',
        bug_hints: [{ level: 1, text: 'Hint' }],
              })

      debugFix.reset()

      expect(debugFix.buggyCode.value).toBe('')
      expect(debugFix.bugHints.value).toHaveLength(0)
    })
  })
})
