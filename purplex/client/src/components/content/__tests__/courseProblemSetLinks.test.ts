/** The course page's problem sets: their order, and links to their problems. */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { ref } from 'vue'
import { createI18n } from 'vue-i18n'
import admin from '@/i18n/locales/en/admin.json'
import common from '@/i18n/locales/en/common.json'
import type { CourseProblem, CourseProblemSet } from '@/types'
import CourseProblemSetsPage from '../CourseProblemSetsPage.vue'
import ProblemSetEditorShell from '../ProblemSetEditorShell.vue'

const params: Record<string, string> = {}
const api = {
  getCourse: vi.fn(),
  getCourseProblemSets: vi.fn(),
  getAvailableProblemSetsForCourse: vi.fn(),
  reorderCourseProblemSets: vi.fn(),
  getProblems: vi.fn(),
  getProblemSet: vi.fn(),
}
const notify = { success: vi.fn(), error: vi.fn() }

vi.mock('vue-router', () => ({ useRoute: () => ({ params }) }))
vi.mock('@/composables/useNotification', () => ({ useNotification: () => ({ notify }) }))
vi.mock('@/composables/useContentContext', () => ({
  provideContentContext: () => ({
    role: ref('instructor'),
    isInstructor: ref(true),
    api: ref(api),
    paths: {
      problemSets: ref('/instructor/problem-sets'),
      editProblem: (slug: string) => `/instructor/problems/${slug}/edit`,
    },
  }),
}))

const i18n = createI18n({
  legacy: false,
  locale: 'en',
  messages: { en: { ...common, ...admin } },
})

async function mountPage(component: typeof CourseProblemSetsPage | typeof ProblemSetEditorShell) {
  const wrapper = mount(component, {
    global: {
      plugins: [i18n],
      stubs: {
        ContentEditorLayout: { template: '<div><slot /></div>' },
        RouterLink: RouterLinkStub,
      },
    },
  })
  await flushPromises()
  return wrapper
}
type Page = Awaited<ReturnType<typeof mountPage>>

const links = (wrapper: Page) =>
  wrapper.findAllComponents(RouterLinkStub).map((l) => [l.text(), l.props('to')])

const problem = (slug: string, can_edit: boolean, is_active = true): CourseProblem => ({
  slug,
  title: `Problem ${slug}`,
  is_active,
  can_edit,
})
const set = (id: number, problems: CourseProblem[] = []): CourseProblemSet => ({
  id,
  problem_set: { slug: `s${id}`, title: `Set ${id}`, problems_count: problems.length, problems },
  order: 0, // what sets added before the fix all have
})

beforeEach(() => {
  vi.clearAllMocks()
  api.getAvailableProblemSetsForCourse.mockResolvedValue([])
})

describe('CourseProblemSetsPage', () => {
  beforeEach(() => {
    params.courseId = 'CS1'
    api.getCourseProblemSets.mockImplementation(() => Promise.resolve([set(1), set(2), set(3)]))
    api.reorderCourseProblemSets.mockResolvedValue(undefined)
  })

  const shown = (wrapper: Page) =>
    wrapper
      .findAll('tbody tr')
      .map((row) => `${row.find('.order-number').text()} ${row.findAll('td')[1].text()}`)
  const button = (wrapper: Page, row: number, title: string) =>
    wrapper.findAll('tbody tr')[row].find(`[title="${title}"]`)

  it('saves the whole order and says so', async () => {
    const wrapper = await mountPage(CourseProblemSetsPage)
    await button(wrapper, 2, 'Move up').trigger('click')
    await flushPromises()
    expect(shown(wrapper)).toEqual(['1 Set 1', '2 Set 3', '3 Set 2'])
    expect(api.reorderCourseProblemSets).toHaveBeenCalledExactlyOnceWith('CS1', [1, 3, 2])

    await button(wrapper, 0, 'Move down').trigger('click')
    await flushPromises()
    expect(api.reorderCourseProblemSets).toHaveBeenLastCalledWith('CS1', [3, 1, 2])
    expect(notify.success).toHaveBeenLastCalledWith('Order saved')
  })

  it('saves clicks made during a save together, after it', async () => {
    let finishFirst = () => {}
    api.reorderCourseProblemSets.mockReturnValueOnce(
      new Promise<void>((resolve) => { finishFirst = resolve })
    )
    const wrapper = await mountPage(CourseProblemSetsPage)
    await button(wrapper, 0, 'Move down').trigger('click')
    await button(wrapper, 1, 'Move down').trigger('click')
    await button(wrapper, 0, 'Move down').trigger('click')
    expect(api.reorderCourseProblemSets).toHaveBeenCalledTimes(1)
    finishFirst()
    await flushPromises()
    expect(api.reorderCourseProblemSets.mock.calls).toEqual([
      ['CS1', [2, 1, 3]],
      ['CS1', [3, 2, 1]],
    ])
    expect(notify.success).toHaveBeenCalledTimes(1)
  })

  it('goes back to the saved order, with an error, when saving fails', async () => {
    api.reorderCourseProblemSets.mockRejectedValue(new Error('no'))
    const wrapper = await mountPage(CourseProblemSetsPage)
    await button(wrapper, 0, 'Move down').trigger('click')
    await flushPromises()
    expect(shown(wrapper)).toEqual(['1 Set 1', '2 Set 2', '3 Set 3'])
    expect(notify.error).toHaveBeenCalledExactlyOnceWith('The order could not be saved')
    expect(notify.success).not.toHaveBeenCalled()
  })

  it("links own problems to the editor and others' to the student page", async () => {
    api.getCourseProblemSets.mockResolvedValue([
      set(1, [
        problem('mine', true),
        problem('off', false, false),
        problem('theirs', false),
      ]),
    ])
    const wrapper = await mountPage(CourseProblemSetsPage)
    expect(wrapper.findAll('.set-problems li').map((li) => li.text())).toEqual([
      'Problem mine',
      'Problem off',
      'Problem theirs',
    ])
    // The student page leaves the inactive one out, so 'theirs' is its second.
    expect(links(wrapper)).toEqual([
      ['Problem mine', '/instructor/problems/mine/edit'],
      ['Problem theirs', '/problem-set/s1?p=1'],
    ])
  })
})

describe('ProblemSetEditorShell', () => {
  it('links the problems that the user can edit', async () => {
    params.slug = 'quiz'
    api.getProblems.mockResolvedValue([
      { slug: 'mine', title: 'My problem', problem_type: 'eipl' },
    ])
    api.getProblemSet.mockResolvedValue({
      slug: 'quiz',
      title: 'Quiz',
      problems_detail: [
        { order: 0, problem: { slug: 'mine' } },
        { order: 1, problem: { slug: 'theirs' } },
      ],
    })
    const wrapper = await mountPage(ProblemSetEditorShell)
    expect(wrapper.findAll('.selected .problem-title').map((el) => el.text())).toEqual([
      'My problem',
      'theirs',
    ])
    expect(links(wrapper)).toEqual([['My problem', '/instructor/problems/mine/edit']])
  })
})
