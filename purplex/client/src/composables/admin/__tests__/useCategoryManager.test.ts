/**
 * The editor loads the categories in every role; when that fails it goes on
 * without the list and the problem keeps the categories it has (#324).
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import axios from 'axios'
import { withSetup } from '../../../test/setup'
import { log } from '../../../utils/logger'
import { useCategoryManager } from '../useCategoryManager'

vi.mock('axios', () => ({
  default: { get: vi.fn() },
}))

const CATEGORY = { id: 3, name: 'Loops', slug: 'loops', description: '', color: '#3b82f6' }

describe('loadCategories', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('reads the endpoint that instructors may read too', async () => {
    vi.mocked(axios.get).mockResolvedValue({ data: [CATEGORY] })
    const manager = withSetup(() => useCategoryManager())

    await manager.loadCategories()

    expect(axios.get).toHaveBeenCalledWith('/api/categories/')
    expect(manager.categories.value).toEqual([CATEGORY])
  })

  it('logs a failure and keeps the selected categories', async () => {
    vi.mocked(axios.get).mockRejectedValue({ response: { status: 403, data: {} } })
    const logged = vi.spyOn(log, 'error').mockImplementation(() => undefined)
    const manager = withSetup(() => useCategoryManager())
    manager.setSelectedIds([3])

    await expect(manager.loadCategories()).resolves.toBeUndefined()

    expect(logged).toHaveBeenCalledOnce()
    expect(manager.categories.value).toEqual([])
    expect(manager.selectedIds.value).toEqual([3])
  })
})
