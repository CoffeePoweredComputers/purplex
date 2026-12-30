/** The problem-set editor's "Canvas link" of a problem. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import { createI18n } from 'vue-i18n'
import admin from '@/i18n/locales/en/admin.json'
import type { ProblemSet } from '@/types'
import ProblemSetEditorShell from '../ProblemSetEditorShell.vue'

const ADDRESS = 'https://purplex.org/embed/abc/'
const VT = { id: 7, name: 'VT Canvas' }
const OTHER = { id: 8, name: 'Another Canvas' }

const api = {
  getProblems: vi.fn(),
  getProblemSet: vi.fn(),
  getLtiRegistrations: vi.fn(),
  getLtiAddress: vi.fn(),
}
const isInstructor = ref(true)

vi.mock('vue-router', () => ({ useRoute: () => ({ params: { slug: 'week-1' } }) }))

vi.mock('@/composables/useContentContext', () => {
  const context = () => ({
    role: ref('instructor'),
    isInstructor,
    api: ref(api),
    paths: { problemSets: ref('/'), editProblem: (slug: string) => slug },
    navigateToList: vi.fn(),
  })
  return { provideContentContext: context, useContentContext: context }
})

const i18n = createI18n({ legacy: false, locale: 'en', messages: { en: admin } })

async function mountEditor() {
  const wrapper = mount(ProblemSetEditorShell, {
    global: {
      plugins: [i18n],
      stubs: {
        ContentEditorLayout: { template: '<div><slot /></div>' },
        RouterLink: { template: '<a><slot /></a>' },
      },
    },
  })
  await flushPromises()
  const row = (title: string) => {
    const found = wrapper.findAll('.problem-item.selected').find(r => r.text().includes(title))
    if (!found) {
      throw new Error(`no row ${title}`)
    }
    return found
  }
  const open = async (title: string) => {
    await row(title).find('.canvas-link-btn').trigger('click')
    await flushPromises()
  }
  return { wrapper, row, open }
}

describe('Canvas link of a problem', () => {
  const writeText = vi.fn()

  beforeEach(() => {
    vi.resetAllMocks()
    isInstructor.value = true
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    api.getProblems.mockResolvedValue([
      { slug: 'p1', title: 'First', problem_type: 'mcq' },
      { slug: 'p2', title: 'Second', problem_type: 'eipl' },
      { slug: 'p3', title: 'Third', problem_type: 'eipl' },
    ])
    api.getProblemSet.mockResolvedValue({
      slug: 'week-1',
      title: 'Week 1',
      problems_detail: [
        { order: 0, problem: { slug: 'p1' } },
        { order: 1, problem: { slug: 'p2' } },
      ],
    } as unknown as ProblemSet)
    api.getLtiRegistrations.mockResolvedValue([VT])
    api.getLtiAddress.mockResolvedValue(ADDRESS)
  })

  afterEach(() => vi.unstubAllGlobals())

  it('shows the address, what to do with it, and copies it', async () => {
    const { wrapper, row, open } = await mountEditor()
    expect(api.getLtiAddress).not.toHaveBeenCalled()

    await open('Second')
    expect(api.getLtiAddress).toHaveBeenCalledExactlyOnceWith('week-1', 'p2', VT.id)
    const field = row('Second').find<HTMLInputElement>('.canvas-link input')
    expect(field.element.value).toBe(ADDRESS)
    expect(row('Second').text()).toContain(
      'In Canvas: new assignment, Submission Type External Tool, paste this address.'
    )
    expect(wrapper.find('.canvas-link select').exists()).toBe(false)

    await row('Second').find('.canvas-link-copy').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(ADDRESS)
    expect(row('Second').find('.canvas-link-copy').text()).toBe('Copied')

    await open('Second')
    expect(wrapper.find('.canvas-link').exists()).toBe(false)
  })

  it('does not say Copied when the browser refuses', async () => {
    writeText.mockRejectedValue(new Error('denied'))
    const { row, open } = await mountEditor()
    await open('First')
    await row('First').find('.canvas-link-copy').trigger('click')
    await flushPromises()
    expect(row('First').find('.canvas-link-copy').text()).toBe('Copy')
  })

  it.each([
    ['no course site is connected', () => api.getLtiRegistrations.mockResolvedValue([])],
    ['the server cannot say', () => api.getLtiRegistrations.mockRejectedValue({ status: 500 })],
    ['the page is the admin one', () => { isInstructor.value = false }],
  ])('is not offered when %s', async (_, given) => {
    given()
    const { wrapper, row } = await mountEditor()
    expect(row('First').exists()).toBe(true)
    expect(wrapper.find('.canvas-link-btn').exists()).toBe(false)
  })

  it('needs the problem to be saved in the set', async () => {
    const { wrapper, row } = await mountEditor()
    await wrapper.find('.problem-item.available').trigger('click')
    const button = row('Third').find('.canvas-link-btn')
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.attributes('title')).toBe('Save the problem set first')
    expect(row('First').find('.canvas-link-btn').attributes('disabled')).toBeUndefined()
  })

  it('asks which course site when there are several', async () => {
    api.getLtiRegistrations.mockResolvedValue([VT, OTHER])
    const { row, open } = await mountEditor()
    await open('First')
    expect(api.getLtiAddress).not.toHaveBeenCalled()
    expect(row('First').find('.canvas-link input').exists()).toBe(false)

    await row('First').find('.canvas-link select').setValue(String(OTHER.id))
    await flushPromises()
    expect(api.getLtiAddress).toHaveBeenCalledExactlyOnceWith('week-1', 'p1', OTHER.id)
    expect(row('First').find('.canvas-link input').exists()).toBe(true)
  })

  it.each([
    [
      { status: 409, code: 'embed_inactive' },
      'An administrator has switched this link off. Ask them to switch it on again.',
    ],
    [
      { status: 409, code: 'problem_inactive' },
      'This problem is inactive, so students cannot open it. Ask an administrator to make it active.',
    ],
    [{ status: 500 }, 'Could not get the link. Please try again.'],
  ])('says why there is no address (%o)', async (refusal, text) => {
    api.getLtiAddress.mockRejectedValue(refusal)
    const { row, open } = await mountEditor()
    await open('First')
    expect(row('First').find('[role="alert"]').text()).toBe(text)
    expect(row('First').find('.canvas-link input').exists()).toBe(false)
  })
})
