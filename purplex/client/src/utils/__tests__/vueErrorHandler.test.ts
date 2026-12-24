/**
 * Both entry points report an error thrown while a component renders, instead
 * of leaving a blank page with nothing in the console (issue #120).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { log } from '../logger'

const { renderError, brokenModule } = vi.hoisted(() => {
  const renderError = new SyntaxError('Invalid linked format')
  const brokenModule = (name: string) => ({
    default: {
      name,
      render() {
        throw renderError
      },
    },
  })
  return { renderError, brokenModule }
})

vi.mock('@/App.vue', () => brokenModule('BrokenApp'))
vi.mock('@/embed/EmbedApp.vue', () => brokenModule('BrokenEmbed'))
vi.mock('@/router', () => ({ default: { install: () => {} } }))
vi.mock('@/store', () => ({ default: { install: () => {}, dispatch: vi.fn() } }))
vi.mock('@/firebaseConfig', () => ({
  ensureFirebaseInitialized: () => Promise.resolve(),
  firebaseAuth: null,
}))

describe('Vue error handler', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="app"></div><div id="embed-app"></div>'
    // main.ts reads the stored language; Node 25+ hides happy-dom's localStorage
    vi.stubGlobal('localStorage', { getItem: () => 'en', setItem: () => {} })
    vi.spyOn(console, 'error').mockImplementation(() => {})
    vi.spyOn(log, 'error')
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
  })

  it.each([
    ['main app', () => import('../../main'), 'BrokenApp'],
    ['embed', () => import('../../embed-main'), 'BrokenEmbed'],
  ])('%s logs a render error with its component', async (_entry, load, component) => {
    await load()

    await vi.waitFor(() => {
      expect(log.error).toHaveBeenCalledWith(
        expect.stringContaining('render'),
        renderError,
        component
      )
    })
    expect(console.error).toHaveBeenCalledWith(
      expect.stringContaining(component),
      renderError
    )
  })
})
