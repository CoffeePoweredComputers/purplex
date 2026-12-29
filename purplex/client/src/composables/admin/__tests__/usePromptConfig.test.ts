import { beforeEach, describe, expect, it } from 'vitest'
import { ref } from 'vue'
import { withSetup } from '@/test/setup'
import { useFunctionSignature } from '../useFunctionSignature'
import { type PromptConfig, usePromptConfig } from '../usePromptConfig'

const TABLE = {
  display_mode: 'function_table',
  display_data: { schema_version: 1, calls: [{ args: [[1, 2], 3], return_value: 6, note: 'kept?' }] },
  image_url: 'https://example.com/old.png',
  image_alt_text: '',
} as unknown as PromptConfig

const TERMINAL: PromptConfig = {
  display_mode: 'terminal',
  display_data: {
    schema_version: 1,
    theme: 'plain',
    runs: [{ label: 'First', interactions: [{ type: 'input', text: '4' }, { type: 'output', text: '16 ' }] }],
  },
  image_url: '',
  image_alt_text: '',
}

const IMAGE: PromptConfig = {
  display_mode: 'image', display_data: {}, image_url: 'https://example.com/a.png', image_alt_text: 'A',
}

describe('usePromptConfig', () => {
  let prompt: ReturnType<typeof usePromptConfig>

  beforeEach(() => {
    prompt = withSetup(() => {
      const signature = useFunctionSignature()
      signature.parse('def f(nums: list[int], k: int) -> int:')
      return usePromptConfig({ signature, language: ref(null) })
    })
  })

  it('starts as an image without an address', () => {
    expect(prompt.displayMode.value).toBe('image')
    expect(prompt.isValidUrl.value).toBe(true)
    expect(prompt.getConfigForApi()).toEqual({
      display_mode: 'image', display_data: {}, image_url: '', image_alt_text: '',
    })
  })

  it.each([
    ['https://example.com/image.png', true],
    ['http://localhost:8000/media/test.jpg', true],
    ['   ', true],
    ['not-a-url', false],
    ['example.com/image.png', false],
    ['//example.com/image.png', false],
    ['javascript:alert(1)', false],
  ])('address %j is valid: %s', (url, isValid) => {
    prompt.setImageUrl(url)
    expect(prompt.isValidUrl.value).toBe(isValid)
  })

  it.each([['table', TABLE], ['terminal', TERMINAL], ['image', IMAGE]])(
    'sends only the mode of an unchanged %s', (_, config) => {
      prompt.loadConfig(config)
      expect(prompt.getConfigForApi()).toEqual({ display_mode: config.display_mode })
    })

  it('sends what changed, with keys it does not know', () => {
    prompt.loadConfig(TERMINAL)
    prompt.updateLine(0, 0, { text: '5' })
    expect(prompt.getConfigForApi()).toEqual({
      display_mode: 'terminal',
      display_data: {
        schema_version: 1,
        theme: 'plain',
        runs: [{ label: 'First', interactions: [{ type: 'input', text: '5' }, { type: 'output', text: '16 ' }] }],
      },
    })
    // The stored object is not the one that is edited
    expect(JSON.stringify(TERMINAL)).toContain('"text":"4"')
    prompt.updateLine(0, 0, { text: '4' })
    expect(prompt.getConfigForApi()).toEqual({ display_mode: 'terminal' })
  })

  it('writes calls by the types of the signature', () => {
    prompt.loadConfig(TABLE)
    const [row] = prompt.calls.testCases.value
    prompt.calls.updateParameterValue(row, 0, '[4]')
    prompt.calls.updateExpected(row, '7')
    expect(prompt.getConfigForApi().display_data).toEqual({
      schema_version: 1, calls: [{ args: [[4], 3], return_value: 7 }],
    })
  })

  it('sends a trimmed image, and only while it is shown', () => {
    prompt.setImageUrl('  https://example.com/image.png ')
    prompt.setAltText(' A picture ')
    expect(prompt.getConfigForApi()).toMatchObject({
      image_url: 'https://example.com/image.png', image_alt_text: 'A picture',
    })
    prompt.setImageUrl('nonsense')
    prompt.setDisplayMode('terminal')
    expect(prompt.getConfigForApi()).not.toHaveProperty('image_url')
  })

  it('gives another mode a row to write in and keeps what the first had', () => {
    prompt.loadConfig(IMAGE)
    prompt.setDisplayMode('function_table')
    expect(prompt.calls.testCases.value).toHaveLength(1)
    expect(prompt.calls.testCases.value[0].inputs).toEqual(['', ''])
    prompt.setDisplayMode('terminal')
    expect(prompt.runs.value).toEqual([{ interactions: [{ type: 'output', text: '' }] }])
    prompt.setDisplayMode('image')
    expect(prompt.getConfigForApi()).toEqual({ display_mode: 'image' })
  })

  it('takes what was sent as stored', () => {
    prompt.setDisplayMode('terminal')
    prompt.updateLine(0, 0, { text: 'hi' })
    prompt.markSaved()
    expect(prompt.isDataEdited.value).toBe(false)
    // The image was not sent, so it is still to be sent once it is shown
    prompt.setImageUrl('https://example.com/a.png')
    prompt.setDisplayMode('image')
    expect(prompt.getConfigForApi()).toMatchObject({ image_url: 'https://example.com/a.png', display_data: {} })
  })

  it('forgets everything for the next problem', () => {
    prompt.loadConfig(TERMINAL)
    prompt.loadConfig(null)
    expect(prompt.displayMode.value).toBe('image')
    expect(prompt.runs.value).toEqual([])
    prompt.loadConfig(TABLE)
    prompt.reset()
    expect(prompt.calls.testCases.value).toEqual([])
    expect(prompt.getConfigForApi()).toHaveProperty('display_data')
  })
})
