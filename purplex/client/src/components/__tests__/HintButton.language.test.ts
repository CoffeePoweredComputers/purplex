import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import HintButton from '../HintButton.vue'
import { problemService } from '../../services/problemService'
import { resetProgrammingLanguagesCache } from '../../composables/useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../test/languageMetadata'

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}))

vi.mock('@/services/problemService', () => ({
  problemService: {
    getHints: vi.fn(),
    getHintContent: vi.fn(),
  },
}))

vi.mock('@/composables/useNotification', () => ({
  useNotification: () => ({ notify: { info: vi.fn(), error: vi.fn(), success: vi.fn() } }),
}))

const HINTS = [
  { type: 'variable_fade', unlocked: true, title: 'Variable Fade', description: '' },
  { type: 'subgoal_highlight', unlocked: true, title: 'Subgoals', description: '' },
  { type: 'suggested_trace', unlocked: true, title: 'Suggested Trace', description: '' },
]

async function mountButton(programmingLanguage?: string) {
  const wrapper = mount(HintButton, {
    props: { problemSlug: 'p1', ...(programmingLanguage ? { programmingLanguage } : {}) },
  })
  await flushPromises()
  return wrapper
}

function hintTypes(wrapper: Awaited<ReturnType<typeof mountButton>>): string[] {
  return (wrapper.vm as unknown as { availableHints: Array<{ type: string }> })
    .availableHints.map(hint => hint.type)
}

describe('HintButton: Suggested Trace by language', () => {
  beforeEach(() => {
    resetProgrammingLanguagesCache()
    vi.mocked(axios.get).mockResolvedValue({ data: LANGUAGE_METADATA })
    vi.mocked(problemService.getHints).mockResolvedValue({
      available_hints: HINTS,
      hints_used: [],
    } as never)
  })

  afterEach(() => {
    resetProgrammingLanguagesCache()
  })

  it('offers Suggested Trace for Python problems', async () => {
    const wrapper = await mountButton('python')
    expect(hintTypes(wrapper)).toEqual(['variable_fade', 'subgoal_highlight', 'suggested_trace'])
    expect(wrapper.find('.hint-badge').text()).toBe('3')
  })

  it('offers Suggested Trace when no language is given (default language)', async () => {
    const wrapper = await mountButton()
    expect(hintTypes(wrapper)).toContain('suggested_trace')
  })

  it('hides Suggested Trace for Java and C problems', async () => {
    const { loadProgrammingLanguages } = await import('../../composables/useProgrammingLanguages')
    await loadProgrammingLanguages()

    for (const language of ['java', 'c']) {
      const wrapper = await mountButton(language)
      expect(hintTypes(wrapper)).toEqual(['variable_fade', 'subgoal_highlight'])
      expect(wrapper.find('.hint-badge').text()).toBe('2')
      wrapper.unmount()
    }
  })

  it('hides Suggested Trace for a language the server does not describe', async () => {
    const wrapper = await mountButton('java')
    // Metadata not loaded in this component: Java is unknown, so no trace.
    expect(hintTypes(wrapper)).not.toContain('suggested_trace')
  })
})
