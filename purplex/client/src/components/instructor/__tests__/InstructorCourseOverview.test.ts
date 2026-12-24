import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createStore } from 'vuex'
import axios from 'axios'
import InstructorCourseOverview from '../InstructorCourseOverview.vue'

vi.mock('axios')
vi.mock('vue-router', () => ({ useRoute: () => ({ params: { courseId: 'CS1' } }) }))
vi.mock('@/utils/logger', () => {
  const log = { info: vi.fn(), error: vi.fn(), debug: vi.fn(), warn: vi.fn() }
  return { log, logger: log }
})

const EXPORT_URL = '/api/instructor/courses/CS1/research-export/'
const zip = new Blob(['zip'])
const saved: string[] = []
const notify = vi.fn()

function serve(myRole: string | null, download: () => Promise<unknown>) {
  vi.mocked(axios.get).mockImplementation((url: string) =>
    url === EXPORT_URL
      ? download()
      : Promise.resolve({
        data: {
          my_role: myRole,
          course_id: 'CS1',
          course_name: 'Intro',
          total_students: 1,
          avg_score: 0,
          problem_set_stats: [],
          activity_by_day: [],
          student_distribution: { completed_all: 0, in_progress: 0, not_started: 1 },
        },
      })
  )
}

async function mountPage(isAdmin = false) {
  const store = createStore({
    modules: { auth: { namespaced: true, getters: { isAdmin: () => isAdmin } } },
  })
  const wrapper = mount(InstructorCourseOverview, {
    global: {
      plugins: [store],
      stubs: { InstructorNavBar: true, CourseTeamManager: true, RouterLink: true },
    },
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  saved.length = 0
  window.$notify = notify
  window.URL.createObjectURL = vi.fn(() => 'blob:x')
  window.URL.revokeObjectURL = vi.fn()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    saved.push(this.download)
  })
})

afterEach(() => {
  delete window.$notify
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

describe('InstructorCourseOverview research export', () => {
  it('downloads the zip, once at a time', async () => {
    let finish!: (value: unknown) => void
    serve('primary', () => new Promise(resolve => { finish = resolve }))
    const button = (await mountPage()).get('.research-export-btn')
    expect(button.text()).toBe('Download research data')

    await button.trigger('click')
    expect(button.attributes('disabled')).toBeDefined()
    finish({ data: zip })
    await flushPromises()

    expect(axios.get).toHaveBeenCalledWith(EXPORT_URL, { responseType: 'blob' })
    expect(saved).toEqual([expect.stringMatching(/^CS1_probe_research_\d{4}-\d\d-\d\d\.zip$/)])
    expect(button.attributes('disabled')).toBeUndefined()
    expect(notify).not.toHaveBeenCalled()
  })

  it('says so when the download fails', async () => {
    serve('primary', () => Promise.reject(new Error('500')))
    const button = (await mountPage()).get('.research-export-btn')
    await button.trigger('click')
    await flushPromises()
    expect(saved).toEqual([])
    expect(notify).toHaveBeenCalledWith(
      expect.objectContaining({ type: 'error', message: 'The research data could not be downloaded' })
    )
    expect(button.attributes('disabled')).toBeUndefined()
  })

  it.each([
    ['primary', false, true],
    ['ta', false, false],
    [null, true, true],
  ])('role %s, admin %s: offered %s', async (role, isAdmin, offered) => {
    serve(role, () => Promise.resolve({ data: zip }))
    const page = await mountPage(isAdmin)
    expect(page.find('.research-export-btn').exists()).toBe(offered)
  })
})
