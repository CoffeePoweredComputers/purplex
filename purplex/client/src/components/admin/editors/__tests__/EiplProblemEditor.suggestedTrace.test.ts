import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import EiplProblemEditor from '../EiplProblemEditor.vue'
import { useProblemEditor } from '../../../../composables/admin/useProblemEditor'
import {
  loadProgrammingLanguages,
  resetProgrammingLanguagesCache,
} from '../../../../composables/useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../../../test/languageMetadata'
import { withSetup } from '../../../../test/setup'

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}))

async function mountEditor(programmingLanguage: string | null) {
  const editor = withSetup(() => useProblemEditor())
  editor.programmingLanguage.value = programmingLanguage
  const wrapper = mount(EiplProblemEditor, {
    props: { editor, slug: null, isEditing: false },
    global: {
      stubs: {
        Editor: true,
        PyTutorModal: true,
        BasicInfoSection: true,
        TestCasesSection: true,
        EditorToolbar: true,
        SegmentationConfigSection: true,
      },
    },
  })
  await flushPromises()
  return { wrapper, editor }
}

function tabLabels(wrapper: Awaited<ReturnType<typeof mountEditor>>['wrapper']): string[] {
  return wrapper.findAll('.hint-tab-button').map(button => button.text())
}

describe('EiplProblemEditor: Suggested Trace tab by language', () => {
  beforeEach(async () => {
    resetProgrammingLanguagesCache()
    vi.mocked(axios.get).mockResolvedValue({ data: LANGUAGE_METADATA })
    await loadProgrammingLanguages()
  })

  afterEach(() => {
    resetProgrammingLanguagesCache()
  })

  it('shows the Suggested Trace tab for Python and new problems', async () => {
    for (const language of ['python', null]) {
      const { wrapper } = await mountEditor(language)
      expect(tabLabels(wrapper)).toHaveLength(3)
      expect(tabLabels(wrapper)[2]).toBe('Suggested Trace')
      wrapper.unmount()
    }
  })

  it('hides the Suggested Trace tab and panel for Java and C', async () => {
    for (const language of ['java', 'c']) {
      const { wrapper, editor } = await mountEditor(language)
      expect(tabLabels(wrapper)).toHaveLength(2)
      expect(tabLabels(wrapper)).not.toContain('Suggested Trace')

      editor.hints.activeTab.value = 'suggested_trace'
      await flushPromises()
      expect(wrapper.find('.hint-config-panel').exists()).toBe(false)
      wrapper.unmount()
    }
  })
})
