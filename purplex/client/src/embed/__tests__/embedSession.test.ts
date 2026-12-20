import axios, { type AxiosAdapter, type AxiosInstance, type InternalAxiosRequestConfig } from 'axios'
import { beforeEach, describe, expect, it } from 'vitest'
import { CONSENT_URL, createEmbedSession, SESSION_URL, SSE_TOKEN_URL } from '../embedSession'

interface Call {
  method: string
  url: string
  authorization: string | null
  body: unknown
}

type Reply = { status: number; data?: unknown }
type Route = (call: Call) => Reply

/** An axios instance whose requests are answered by `route` and recorded. */
function fakeHttp(route: Route): { http: AxiosInstance; calls: Call[] } {
  const calls: Call[] = []
  const adapter: AxiosAdapter = (config: InternalAxiosRequestConfig) => {
    const call: Call = {
      method: (config.method ?? 'get').toUpperCase(),
      url: config.url ?? '',
      authorization: (config.headers?.Authorization as string | undefined) ?? null,
      body: typeof config.data === 'string' ? JSON.parse(config.data) : config.data,
    }
    calls.push(call)
    const reply = route(call)
    const response = {
      data: reply.data ?? {},
      status: reply.status,
      statusText: String(reply.status),
      headers: {},
      config,
    }
    if (reply.status >= 400) {
      return Promise.reject(new axios.AxiosError('failed', String(reply.status), config, null, response))
    }
    return Promise.resolve(response)
  }
  return { http: axios.create({ adapter }), calls }
}

/** In-memory Storage. */
function memoryStorage(): Storage {
  const items = new Map<string, string>()
  return {
    get length() {
      return items.size
    },
    clear: () => items.clear(),
    getItem: (key: string) => items.get(key) ?? null,
    key: (index: number) => [...items.keys()][index] ?? null,
    removeItem: (key: string) => {
      items.delete(key)
    },
    setItem: (key: string, value: string) => {
      items.set(key, value)
    },
  }
}

/** Storage that throws on every access, like blocked third-party storage. */
const blockedStorage = new Proxy({} as Storage, {
  get() {
    throw new DOMException('blocked', 'SecurityError')
  },
})

let sessionsStarted = 0

/** Answers like the API: each session gets a new token. */
function api(overrides: (call: Call) => Reply | undefined = () => undefined): Route {
  return (call) => {
    const override = overrides(call)
    if (override) {
      return override
    }
    if (call.url === SESSION_URL) {
      sessionsStarted += 1
      return { status: 201, data: { token: `tok-${sessionsStarted}`, expires_in: 7200, problem_slug: 'p' } }
    }
    if (call.url === SSE_TOKEN_URL) {
      return { status: 200, data: { sse_token: 'sse-1' } }
    }
    return { status: 200, data: { ok: true } }
  }
}

beforeEach(() => {
  sessionsStarted = 0
})

describe('createEmbedSession', () => {
  it('starts a session with the public id and sends the token as Authorization: Embed', async () => {
    const { http, calls } = fakeHttp(api())
    createEmbedSession({ publicId: 'pub1', http, storage: memoryStorage() }).install()

    await http.get('/api/embed/problem/')

    expect(calls.map(c => [c.method, c.url])).toEqual([
      ['POST', SESSION_URL],
      ['GET', '/api/embed/problem/'],
    ])
    expect(calls[0].body).toEqual({ public_id: 'pub1' })
    expect(calls[0].authorization).toBeNull()
    expect(calls[1].authorization).toBe('Embed tok-1')
  })

  it('starts one session for concurrent first requests', async () => {
    const { http, calls } = fakeHttp(api())
    createEmbedSession({ publicId: 'pub1', http, storage: memoryStorage() }).install()

    await Promise.all([http.get('/a/'), http.get('/b/'), http.get('/c/')])

    expect(calls.filter(c => c.url === SESSION_URL)).toHaveLength(1)
    expect(calls.filter(c => c.url !== SESSION_URL).map(c => c.authorization)).toEqual([
      'Embed tok-1',
      'Embed tok-1',
      'Embed tok-1',
    ])
  })

  it('keeps the token in sessionStorage and reuses it after a reload', async () => {
    const storage = memoryStorage()
    const first = fakeHttp(api())
    createEmbedSession({ publicId: 'pub1', http: first.http, storage }).install()
    await first.http.get('/a/')
    expect(storage.getItem('purplex_embed_token:pub1')).toBe('tok-1')

    // A reload: a new provider over the same storage starts no new session.
    const second = fakeHttp(api())
    createEmbedSession({ publicId: 'pub1', http: second.http, storage }).install()
    await second.http.get('/a/')
    expect(second.calls.map(c => [c.url, c.authorization])).toEqual([['/a/', 'Embed tok-1']])
  })

  it('keeps tokens of different embeds apart', async () => {
    const storage = memoryStorage()
    storage.setItem('purplex_embed_token:other', 'other-token')
    const { http, calls } = fakeHttp(api())
    createEmbedSession({ publicId: 'pub1', http, storage }).install()
    await http.get('/a/')
    expect(calls[0].url).toBe(SESSION_URL)
  })

  it('sends the visitor language when the session starts', async () => {
    const { http, calls } = fakeHttp(api())
    createEmbedSession({ publicId: 'pub1', language: 'es', http, storage: memoryStorage() }).install()
    await http.get('/a/')
    expect(calls[0].body).toEqual({ public_id: 'pub1', language: 'es' })
  })

  it('keeps tokens of different languages apart', async () => {
    const storage = memoryStorage()
    const first = fakeHttp(api())
    createEmbedSession({ publicId: 'pub1', language: 'en', http: first.http, storage }).install()
    await first.http.get('/a/')
    expect(storage.getItem('purplex_embed_token:pub1:en')).toBe('tok-1')

    // The same tab reopened in another language is another visitor.
    const second = fakeHttp(api())
    createEmbedSession({ publicId: 'pub1', language: 'mi', http: second.http, storage }).install()
    await second.http.get('/a/')
    expect(second.calls[0].body).toEqual({ public_id: 'pub1', language: 'mi' })
    expect(storage.getItem('purplex_embed_token:pub1:mi')).toBe('tok-2')
  })

  it('works with blocked storage, keeping the token in memory', async () => {
    const { http, calls } = fakeHttp(api())
    createEmbedSession({ publicId: 'pub1', http, storage: blockedStorage }).install()
    await http.get('/a/')
    await http.get('/b/')
    expect(calls.filter(c => c.url === SESSION_URL)).toHaveLength(1)
    expect(calls[calls.length - 1].authorization).toBe('Embed tok-1')
  })

  it('on a 401 starts a new session once and retries the request once', async () => {
    const storage = memoryStorage()
    storage.setItem('purplex_embed_token:pub1', 'expired')
    const { http, calls } = fakeHttp(
      api(call => (call.authorization === 'Embed expired' ? { status: 401 } : undefined))
    )
    createEmbedSession({ publicId: 'pub1', http, storage }).install()

    const response = await http.get('/a/')

    expect(response.status).toBe(200)
    expect(calls.map(c => [c.url, c.authorization])).toEqual([
      ['/a/', 'Embed expired'],
      [SESSION_URL, null],
      ['/a/', 'Embed tok-1'],
    ])
    expect(storage.getItem('purplex_embed_token:pub1')).toBe('tok-1')
  })

  it('does not retry a second time when the retry is refused too', async () => {
    const { http, calls } = fakeHttp(api(call => (call.url === '/a/' ? { status: 401 } : undefined)))
    createEmbedSession({ publicId: 'pub1', http, storage: memoryStorage() }).install()

    await expect(http.get('/a/')).rejects.toMatchObject({ response: { status: 401 } })
    expect(calls.filter(c => c.url === '/a/')).toHaveLength(2)
    expect(calls.filter(c => c.url === SESSION_URL)).toHaveLength(2)
  })

  it('shares one new session between concurrent 401s', async () => {
    const storage = memoryStorage()
    storage.setItem('purplex_embed_token:pub1', 'expired')
    const { http, calls } = fakeHttp(
      api(call => (call.authorization === 'Embed expired' ? { status: 401 } : undefined))
    )
    createEmbedSession({ publicId: 'pub1', http, storage }).install()

    await Promise.all([http.get('/a/'), http.get('/b/')])

    expect(calls.filter(c => c.url === SESSION_URL)).toHaveLength(1)
  })

  it('records the notice again for the new visitor after a 401 when it was accepted', async () => {
    const expired = new Set<string>()
    const { http, calls } = fakeHttp(
      api(call => (expired.has(call.authorization ?? '') ? { status: 401 } : undefined))
    )
    const session = createEmbedSession({ publicId: 'pub1', http, storage: memoryStorage() })
    session.install()
    await session.grantConsent()

    expired.add('Embed tok-1')
    await http.get('/a/')

    expect(calls.map(c => [c.url, c.authorization])).toEqual([
      [SESSION_URL, null],
      [CONSENT_URL, 'Embed tok-1'],
      ['/a/', 'Embed tok-1'],
      [SESSION_URL, null],
      [CONSENT_URL, 'Embed tok-2'],
      ['/a/', 'Embed tok-2'],
    ])
  })

  it('does not record consent on a new session the visitor never accepted', async () => {
    const storage = memoryStorage()
    storage.setItem('purplex_embed_token:pub1', 'expired')
    const { http, calls } = fakeHttp(
      api(call => (call.authorization === 'Embed expired' ? { status: 401 } : undefined))
    )
    createEmbedSession({ publicId: 'pub1', http, storage }).install()
    await http.get('/a/')
    expect(calls.some(c => c.url === CONSENT_URL)).toBe(false)
  })

  it('surfaces a refused session start (demo limit) to the caller', async () => {
    const { http } = fakeHttp(
      api(call =>
        call.url === SESSION_URL
          ? { status: 429, data: { code: 'demo_limit_reached', error: 'Demo limit reached' } }
          : undefined
      )
    )
    const session = createEmbedSession({ publicId: 'pub1', http, storage: memoryStorage() })
    session.install()
    await expect(session.grantConsent()).rejects.toMatchObject({
      response: { status: 429, data: { code: 'demo_limit_reached' } },
    })
  })

  it('gets SSE tokens with the embed token', async () => {
    const { http, calls } = fakeHttp(api())
    const session = createEmbedSession({ publicId: 'pub1', http, storage: memoryStorage() })
    session.install()
    await expect(session.sseToken()).resolves.toBe('sse-1')
    expect(calls[calls.length - 1]).toMatchObject({ method: 'POST', url: SSE_TOKEN_URL, authorization: 'Embed tok-1' })
  })

  it('uninstalls its interceptors', async () => {
    const { http, calls } = fakeHttp(api())
    const uninstall = createEmbedSession({ publicId: 'pub1', http, storage: memoryStorage() }).install()
    uninstall()
    await http.get('/a/')
    expect(calls).toEqual([expect.objectContaining({ url: '/a/', authorization: null })])
  })
})
