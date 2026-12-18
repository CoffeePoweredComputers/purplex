import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, VueWrapper } from '@vue/test-utils'
import axios from 'axios'
import { resetProgrammingLanguagesCache } from '../../../composables/useProgrammingLanguages'
import { LANGUAGE_METADATA } from '../../../test/languageMetadata'

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}))

vi.mock('@/utils/logger', () => ({
  log: { debug: vi.fn(), error: vi.fn(), info: vi.fn(), warn: vi.fn() },
}))

vi.mock('ace-builds', () => ({
  default: { require: vi.fn(() => ({})) },
}))

vi.mock('vue3-ace-editor', () => ({
  VAceEditor: {
    name: 'VAceEditor',
    props: ['lang', 'theme', 'mode', 'style', 'value', 'options'],
    emits: ['init', 'update:value'],
    template: '<div class="mock-ace-editor"></div>',
  },
}))

// The editor's bundled Ace modes: loading one registers it with Ace.
const loadedModes = vi.hoisted(() => [] as string[])
vi.mock('ace-builds/src-noconflict/mode-python', () => ({}))
vi.mock('ace-builds/src-noconflict/mode-java', () => {
  loadedModes.push('java')
  return {}
})
vi.mock('ace-builds/src-noconflict/mode-c_cpp', () => {
  loadedModes.push('c_cpp')
  return {}
})
vi.mock('ace-builds/src-noconflict/theme-tomorrow', () => ({}))
vi.mock('ace-builds/src-noconflict/theme-tomorrow_night_eighties', () => ({}))

const mockGet = vi.mocked(axios.get)

describe('Editor language', () => {
  let wrapper: VueWrapper | null = null

  async function mountEditor(props: Record<string, unknown>): Promise<VueWrapper> {
    const Editor = (await import('../Editor.vue')).default
    wrapper = mount(Editor, { props: { value: 'x', ...props } })
    return wrapper
  }

  function aceLang(): string {
    return wrapper!.findComponent({ name: 'VAceEditor' }).props('lang') as string
  }

  beforeEach(() => {
    resetProgrammingLanguagesCache()
    mockGet.mockReset()
    mockGet.mockResolvedValue({ data: LANGUAGE_METADATA })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    resetProgrammingLanguagesCache()
  })

  it('without a language, passes the legacy lang prop through and fetches nothing', async () => {
    await mountEditor({ lang: 'text' })
    await flushPromises()
    expect(aceLang()).toBe('text')
    expect(mockGet).not.toHaveBeenCalled()

    wrapper!.unmount()
    await mountEditor({})
    expect(aceLang()).toBe('python')
  })

  it('python uses the python mode straight away', async () => {
    await mountEditor({ language: 'python' })
    expect(aceLang()).toBe('python')
    await flushPromises()
    expect(aceLang()).toBe('python')
  })

  it('java shows plain text until its mode is loaded, then the java mode', async () => {
    await mountEditor({ language: 'java' })
    expect(aceLang()).toBe('text')

    await flushPromises()
    expect(mockGet).toHaveBeenCalledWith('/api/programming-languages/')
    expect(loadedModes).toContain('java')
    expect(aceLang()).toBe('java')
  })

  it('c maps to the c_cpp mode from the metadata', async () => {
    await mountEditor({ language: 'c' })
    await flushPromises()
    expect(loadedModes).toContain('c_cpp')
    expect(aceLang()).toBe('c_cpp')
  })

  it('switches mode when the language changes', async () => {
    await mountEditor({ language: 'java' })
    await flushPromises()
    expect(aceLang()).toBe('java')

    await wrapper!.setProps({ language: 'python' })
    await flushPromises()
    expect(aceLang()).toBe('python')
  })

  it('a language the server does not list stays plain text', async () => {
    await mountEditor({ language: 'cobol' })
    await flushPromises()
    expect(aceLang()).toBe('text')
  })

  it('stays plain text when the metadata cannot be loaded', async () => {
    mockGet.mockReset()
    mockGet.mockRejectedValue(new Error('offline'))
    await mountEditor({ language: 'java' })
    await flushPromises()
    expect(aceLang()).toBe('text')
  })
})
