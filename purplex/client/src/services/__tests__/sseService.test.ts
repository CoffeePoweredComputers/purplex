import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { sseService } from '../sseService'
import { setSSETokenSource } from '../sseTokenSource'

/** Records EventSources so a test can play the server's events. */
class FakeEventSource {
  static CLOSED = 2
  static instances: FakeEventSource[] = []
  readyState = 1
  closed = false
  onopen: (() => void) | null = null
  onmessage: (() => void) | null = null
  onerror: (() => void) | null = null
  private listeners = new Map<string, Array<(event: MessageEvent) => void>>()

  constructor(public url: string) {
    FakeEventSource.instances.push(this)
  }

  addEventListener(name: string, listener: (event: MessageEvent) => void): void {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), listener])
  }

  close(): void {
    this.closed = true
    this.readyState = FakeEventSource.CLOSED
  }

  emit(name: string, data: unknown): void {
    for (const listener of this.listeners.get(name) ?? []) {
      listener({ data: JSON.stringify(data) } as MessageEvent)
    }
  }
}

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('sseService', () => {
  it('puts the registered source token in the stream URL', async () => {
    setSSETokenSource(() => Promise.resolve('sse token/1'))
    await sseService.connectToTask('task-1', vi.fn())
    expect(FakeEventSource.instances[0].url).toBe('/api/tasks/task-1/stream/?sse_token=sse%20token%2F1')
  })

  it('opens the stream without a token when the source has none', async () => {
    setSSETokenSource(() => Promise.resolve(null))
    await sseService.connectToTask('task-2', vi.fn())
    expect(FakeEventSource.instances[0].url).toBe('/api/tasks/task-2/stream/')
  })

  it('reports the server deadline ("timeout" event) once and does not reconnect', async () => {
    vi.useFakeTimers()
    setSSETokenSource(() => Promise.resolve('sse'))
    const onTimeout = vi.fn()
    const onError = vi.fn()
    await sseService.connectToTask('task-3', vi.fn(), { onTimeout, onError })
    const source = FakeEventSource.instances[0]

    source.emit('timeout', { task_id: 'task-3', message: 'Stream time limit reached' })
    source.onerror?.()
    await vi.runAllTimersAsync()

    expect(onTimeout).toHaveBeenCalledTimes(1)
    expect(onError).not.toHaveBeenCalled()
    expect(source.closed).toBe(true)
    expect(FakeEventSource.instances).toHaveLength(1)
    vi.useRealTimers()
  })
})
