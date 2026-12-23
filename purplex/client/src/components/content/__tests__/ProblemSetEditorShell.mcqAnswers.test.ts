/** The editor's switch for showing MCQ answers (ProblemSet.reveal_mcq_answers). */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import { createI18n } from 'vue-i18n'
import admin from '@/i18n/locales/en/admin.json'
import type { ProblemSet } from '@/types'
import ProblemSetEditorShell from '../ProblemSetEditorShell.vue'

const LABEL = 'Show the correct answer after each multiple-choice submission'

const params: { slug?: string } = {}
const api = {
  getProblems: vi.fn(),
  getProblemSet: vi.fn(),
  createProblemSet: vi.fn(),
  updateProblemSet: vi.fn(),
}

vi.mock('vue-router', () => ({ useRoute: () => ({ params }) }))

vi.mock('@/composables/useContentContext', () => ({
  provideContentContext: () => ({
    role: ref('instructor'),
    isInstructor: ref(true),
    api: ref(api),
    paths: { problemSets: ref('/instructor/problem-sets') },
    navigateToList: vi.fn(),
  }),
}))

const i18n = createI18n({ legacy: false, locale: 'en', messages: { en: admin } })

async function mountEditor(problemSet?: ProblemSet) {
  params.slug = problemSet?.slug
  api.getProblemSet.mockResolvedValue(problemSet)
  const wrapper = mount(ProblemSetEditorShell, {
    global: {
      plugins: [i18n],
      stubs: { ContentEditorLayout: { template: '<div><slot /></div>' } },
    },
  })
  await flushPromises()
  const label = wrapper.findAll('label.checkbox-label').find((l) => l.text() === LABEL)
  if (!label) {
    throw new Error('the switch is not in the form')
  }
  const box = label.find<HTMLInputElement>('input[type="checkbox"]')
  return { wrapper, box }
}

describe('ProblemSetEditorShell: showing MCQ answers', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getProblems.mockResolvedValue([])
    api.createProblemSet.mockResolvedValue({ slug: 'new', title: 'New' })
    api.updateProblemSet.mockResolvedValue({ slug: 'quiz', title: 'Quiz' })
  })

  it('is on for a new problem set', async () => {
    const { wrapper, box } = await mountEditor()
    expect(box.element.checked).toBe(true)
    await wrapper.find('#title').setValue('New')
    await wrapper.find('form').trigger('submit')
    expect(api.createProblemSet).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'New', reveal_mcq_answers: true })
    )
  })

  it.each([true, false])('loads %s and saves the other state', async (saved) => {
    const { wrapper, box } = await mountEditor({
      slug: 'quiz',
      title: 'Quiz',
      reveal_mcq_answers: saved,
    })
    expect(box.element.checked).toBe(saved)
    await box.setValue(!saved)
    await wrapper.find('form').trigger('submit')
    expect(api.updateProblemSet).toHaveBeenCalledWith(
      'quiz',
      expect.objectContaining({ reveal_mcq_answers: !saved })
    )
  })
})
