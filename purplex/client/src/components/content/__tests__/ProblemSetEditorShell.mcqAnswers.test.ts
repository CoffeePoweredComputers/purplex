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
  getLtiRegistrations: vi.fn().mockResolvedValue([]),
}

vi.mock('vue-router', () => ({ useRoute: () => ({ params }) }))

vi.mock('@/composables/useContentContext', () => ({
  provideContentContext: () => ({
    role: ref('instructor'),
    isInstructor: ref(true),
    api: ref(api),
    paths: {
      problemSets: ref('/instructor/problem-sets'),
      editProblem: (slug: string) => `/instructor/problems/${slug}/edit`,
    },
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

  describe('note about other sets that show the answer', () => {
    const mcq = (slug: string, shownIn: Array<{ slug: string | null; title: string | null }>) => ({
      slug,
      title: slug,
      problem_type: 'mcq',
      answer_shown_in: shownIn,
    })
    const quiz = (reveal: boolean): ProblemSet => ({
      slug: 'quiz',
      title: 'Quiz',
      reveal_mcq_answers: reveal,
      problems_detail: [
        { order: 0, problem: { slug: 'm1' } },
        { order: 1, problem: { slug: 'm2' } },
      ] as unknown as ProblemSet['problems_detail'],
    })
    const note = (wrapper: Awaited<ReturnType<typeof mountEditor>>['wrapper']) =>
      wrapper.find('.validation-warning')

    beforeEach(() => {
      api.getProblems.mockResolvedValue([
        mcq('m1', [
          { slug: 'quiz', title: 'Quiz' },
          { slug: 'practice', title: 'Practice' },
          { slug: null, title: null },
        ]),
        mcq('m2', [
          { slug: 'practice', title: 'Practice' },
          { slug: null, title: null },
        ]),
        mcq('m3', [{ slug: 'unrelated', title: 'Unrelated' }]),
      ])
    })

    it('names each other set once, and not this one', async () => {
      const { wrapper } = await mountEditor(quiz(false))
      expect(note(wrapper).text()).toContain(
        'Students can still see some of these multiple-choice answers in: ' +
          'Practice, another public problem set'
      )
      expect(note(wrapper).text()).not.toContain('Quiz')
      expect(note(wrapper).text()).not.toContain('Unrelated')
    })

    it('appears only while the answers are withheld', async () => {
      const { wrapper, box } = await mountEditor(quiz(true))
      expect(note(wrapper).exists()).toBe(false)
      await box.setValue(false)
      expect(note(wrapper).exists()).toBe(true)
    })

    it('is absent when no other set shows the answers', async () => {
      api.getProblems.mockResolvedValue([mcq('m1', [{ slug: 'quiz', title: 'Quiz' }])])
      const { wrapper } = await mountEditor(quiz(false))
      expect(note(wrapper).exists()).toBe(false)
    })
  })
})
