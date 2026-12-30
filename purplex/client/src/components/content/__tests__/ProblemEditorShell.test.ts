/** The problem editor page: loading, saving, leaving, and which editor it shows. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import axios from 'axios'
import { defineComponent, h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { resetProgrammingLanguagesCache } from '../../../composables/useProgrammingLanguages'
import { fakeApi, respond, stored } from '../../admin/authoring/__tests__/panel'
import AuthoringPanel from '../../admin/authoring/AuthoringPanel.vue'
import ProblemEditorShell from '../ProblemEditorShell.vue'

vi.mock('axios', () => ({ default: { get: vi.fn(), put: vi.fn() } }))

const context = vi.hoisted(() => ({ api: { value: {} as Record<string, unknown> } }))
vi.mock('@/composables/useContentContext', () => {
  const value = {
    api: context.api,
    role: { value: 'admin' },
    isInstructor: { value: false },
    paths: {
      problems: { value: '/problems' },
      editProblem: (slug: string) => `/problems/${slug}/edit`,
    },
    navigateToList: vi.fn(),
  }
  const use = () => value
  return { provideContentContext: use, useContentContext: use, useContentContextOptional: use }
})

const Stub = defineComponent({ render: () => h('div', { class: 'elsewhere' }) })

async function openAt(path: string, api: ReturnType<typeof fakeApi>) {
  context.api.value = api
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/problems', component: Stub },
      { path: '/problems/new', component: ProblemEditorShell },
      { path: '/problems/:slug/edit', component: ProblemEditorShell },
    ],
  })
  await router.push(path)
  const wrapper = mount(defineComponent({ render: () => h(RouterView) }), {
    attachTo: document.body,
    global: { plugins: [router], stubs: { Editor: true, AdminNavBar: true } },
  })
  await flushPromises()
  return { router, wrapper, at: (id: string) => wrapper.find(`[data-testid="${id}"]`) }
}

/** Write what the server then says it stored, and save. */
async function writeAndSave(wrapper: VueWrapper) {
  const panel = wrapper.findComponent(AuthoringPanel)
  const { form, testCases } = panel.props('editor')
  const { title, description, tags, function_signature, reference_solution, test_cases } = stored('eipl')
  form.setForm({ title, description, tags, function_signature, reference_solution })
  await flushPromises()
  testCases.setTestCases(test_cases.map(({ id: _, ...test }) => test))
  await flushPromises()
  panel.vm.$emit('save')
  await flushPromises()
}

let confirm: ReturnType<typeof vi.fn>

beforeEach(() => {
  resetProgrammingLanguagesCache()
  vi.mocked(axios.get).mockImplementation(respond)
  confirm = vi.fn(() => false)
  vi.stubGlobal('confirm', confirm)
})

afterEach(() => {
  vi.unstubAllGlobals()
  resetProgrammingLanguagesCache()
  document.body.innerHTML = ''
})

describe('ProblemEditorShell', () => {
  it('opens a stored problem without changes, in the window\'s height', async () => {
    const { at, wrapper } = await openAt('/problems/p/edit', fakeApi(stored('debug_fix')))
    expect(at('authoring-save-status').text()).toBe('No changes')
    expect(document.body.classList).toContain('full-height-page')
    wrapper.unmount()
    expect(document.body.classList).not.toContain('full-height-page')
  })

  it('never shows an empty form for a problem that did not load', async () => {
    const api = fakeApi(stored('eipl'))
    api.getProblem.mockRejectedValueOnce(new Error('offline'))
    const { at } = await openAt('/problems/p/edit', api)
    expect(at('authoring-panel').exists()).toBe(false)
    expect(at('authoring-load-error').text()).toContain('The problem could not be loaded.')
    await at('authoring-retry').trigger('click')
    await flushPromises()
    expect(at('authoring-panel').exists()).toBe(true)
  })

  it('does not open a problem whose hints did not load', async () => {
    const api = fakeApi(stored('eipl'))
    api.getProblemHints.mockRejectedValueOnce(new Error('offline'))
    const { at } = await openAt('/problems/p/edit', api)
    expect(at('authoring-load-error').exists()).toBe(true)
  })

  it('asks before leaving with unsaved changes, and not without', async () => {
    const { at, router } = await openAt('/problems/p/edit', fakeApi(stored('eipl')))
    await at('authoring-field-title').setValue('Changed')
    await router.push('/problems')
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.path).toBe('/problems/p/edit')

    const unload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(unload)
    expect(unload.defaultPrevented).toBe(true)

    await at('authoring-field-title').setValue('Evens')
    await router.push('/problems')
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.path).toBe('/problems')
  })

  it('goes to the address of a created problem without asking or loading again', async () => {
    const api = fakeApi(stored('eipl'))
    const { router, wrapper } = await openAt('/problems/new', api)
    await writeAndSave(wrapper)
    expect(api.createProblem).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.path).toBe('/problems/p/edit')
    expect(confirm).not.toHaveBeenCalled()
    expect(api.getProblem).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="authoring-save-status"]').text()).toBe('No changes')
  })

  it('stays with unsaved changes when only the hints were not saved', async () => {
    const api = fakeApi(stored('eipl'))
    api.updateHints.mockRejectedValueOnce(new Error('no'))
    const { router, wrapper } = await openAt('/problems/new', api)
    await writeAndSave(wrapper)
    expect(router.currentRoute.value.path).toBe('/problems/p/edit')
    expect(wrapper.find('[data-testid="authoring-save-status"]').text()).toBe('Unsaved changes')

    // The next save updates the problem that is there
    wrapper.findComponent(AuthoringPanel).vm.$emit('save')
    await flushPromises()
    expect(api.createProblem).toHaveBeenCalledTimes(1)
    expect(api.updateProblem).toHaveBeenCalledTimes(1)
  })

  it('another type alone is nothing to lose', async () => {
    const { at, router } = await openAt('/problems/new', fakeApi(stored('eipl')))
    await at('authoring-field-problem_type').setValue('debug_fix')
    await flushPromises()
    expect(at('authoring-tab-bug').exists()).toBe(true)
    await router.push('/problems')
    expect(confirm).not.toHaveBeenCalled()
  })

  it('says so when the types did not load', async () => {
    vi.mocked(axios.get).mockRejectedValue(new Error('offline'))
    const { at } = await openAt('/problems/new', fakeApi(stored('eipl')))
    expect(at('authoring-load-error').text()).toContain('The editor could not be loaded.')
  })
})
