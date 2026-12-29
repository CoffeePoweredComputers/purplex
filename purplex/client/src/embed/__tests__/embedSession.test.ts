import axios, { type AxiosAdapter, type AxiosInstance, type InternalAxiosRequestConfig } from 'axios'
import { beforeEach, describe, expect, it } from 'vitest'
import {
  CONSENT_URL,
  createEmbedSession,
  LAST_SUBMISSION_URL,
  LTI_GRADE_URL,
  MissingLaunchError,
  SCORE_URL,
  SESSION_URL,
  SSE_TOKEN_URL,
} from '../embedSession'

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

describe('identified (PrairieLearn) sessions', () => {
  it('starts from the launch, in the body, once, and keeps the token in memory only', async () => {
    const storage = memoryStorage()
    const { http, calls } = fakeHttp(call =>
      call.url === SESSION_URL
        ? { status: 201, data: { token: 'tok-pl', expires_in: 7200, problem_slug: 'p' } }
        : { status: 200, data: { ok: true } }
    )
    const session = createEmbedSession({ publicId: 'pl1', http, storage, identified: true })
    session.install()

    await expect(session.token()).rejects.toBeInstanceOf(MissingLaunchError)
    session.setLaunch('pxl1.body.mac')
    expect(await session.token()).toBe('tok-pl')
    await http.get('/api/embed/problem/')

    const sessionCalls = calls.filter(call => call.url === SESSION_URL)
    expect(sessionCalls).toHaveLength(1)
    expect(sessionCalls[0].body).toEqual({ public_id: 'pl1', launch: 'pxl1.body.mac' })
    expect(sessionCalls[0].url).not.toContain('pxl1')
    expect(calls.at(-1)?.authorization).toBe('Embed tok-pl')
    expect(storage.length).toBe(0)
  })

  it('sends the visitor language with the launch', async () => {
    const { http, calls } = fakeHttp(() => ({
      status: 201,
      data: { token: 'tok-pl', expires_in: 7200, problem_slug: 'p' },
    }))
    const session = createEmbedSession({
      publicId: 'pl1',
      language: 'es',
      http,
      storage: null,
      identified: true,
    })
    session.install()
    session.setLaunch('pxl1.body.mac')
    await session.token()
    expect(calls[0].body).toEqual({ public_id: 'pl1', language: 'es', launch: 'pxl1.body.mac' })
  })

  it('sends the login state of an LTI launch along', async () => {
    const { http, calls } = fakeHttp(() => ({
      status: 201,
      data: { token: 'tok-lti', expires_in: 7200, problem_slug: 'p' },
    }))
    const session = createEmbedSession({ publicId: 'l1', http, storage: null, identified: true })
    session.setLaunch('code', 'the-state')
    expect(await session.token()).toBe('tok-lti')
    expect(calls[0].body).toEqual({ public_id: 'l1', launch: 'code', state: 'the-state' })
  })

  it('does not start a new session on a 401', async () => {
    let problemCalls = 0
    const { http, calls } = fakeHttp(call => {
      if (call.url === SESSION_URL) {
        return { status: 201, data: { token: 'tok-pl', expires_in: 7200, problem_slug: 'p' } }
      }
      problemCalls += 1
      return { status: 401, data: { code: 'invalid_token' } }
    })
    const session = createEmbedSession({ publicId: 'pl1', http, storage: null, identified: true })
    session.install()
    session.setLaunch('pxl1.body.mac')

    await expect(http.get('/api/embed/problem/')).rejects.toMatchObject({
      response: { status: 401 },
    })
    expect(problemCalls).toBe(1)
    expect(calls.filter(call => call.url === SESSION_URL)).toHaveLength(1)
  })

  it('reads and records consent and fetches score tokens', async () => {
    const status = {
      ai_processing: { required: true, granted: true },
      research_use: { granted: false, decided: true },
    }
    const { http, calls } = fakeHttp(call => {
      if (call.url === SESSION_URL) {
        return { status: 201, data: { token: 'tok-pl', expires_in: 7200, problem_slug: 'p' } }
      }
      if (call.url === SCORE_URL) {
        return { status: 200, data: { score: 1, score_token: 'pxs1.t.m' } }
      }
      return { status: call.method === 'POST' ? 201 : 200, data: status }
    })
    const session = createEmbedSession({ publicId: 'pl1', http, storage: null, identified: true })
    session.install()
    session.setLaunch('pxl1.body.mac')

    expect(await session.consentStatus()).toEqual(status)
    expect(await session.recordConsent({ ai_processing: true, research_use: false })).toEqual(
      status
    )
    expect(await session.scoreToken('sub-1')).toBe('pxs1.t.m')

    const consentPost = calls.find(call => call.url === CONSENT_URL && call.method === 'POST')
    expect(consentPost?.body).toEqual({ ai_processing: true, research_use: false })
    const scorePost = calls.find(call => call.url === SCORE_URL)
    expect(scorePost?.body).toEqual({ submission_id: 'sub-1' })
  })

  it('asks where the grade of an LTI embed is', async () => {
    const grade = { state: 'sent', score: 100 }
    const { http, calls } = fakeHttp(call =>
      call.url === SESSION_URL
        ? { status: 201, data: { token: 'tok-lti', expires_in: 7200, problem_slug: 'p' } }
        : { status: 200, data: grade }
    )
    const session = createEmbedSession({ publicId: 'lti1', http, storage: null, identified: true })
    session.install()
    session.setLaunch('code', 'state')
    expect(await session.ltiGrade()).toEqual(grade)
    expect(calls.at(-1)).toMatchObject({ method: 'GET', url: LTI_GRADE_URL })
  })

  it.each([[{ submission_id: 's1' }], [null]])('reads the last submission: %o', async submission => {
    const { http, calls } = fakeHttp(call =>
      call.url === SESSION_URL
        ? { status: 201, data: { token: 'tok-pl', expires_in: 7200, problem_slug: 'p' } }
        : { status: 200, data: { submission } }
    )
    const session = createEmbedSession({ publicId: 'pl1', http, storage: null, identified: true })
    session.install()
    session.setLaunch('pxl1.body.mac')
    expect(await session.lastSubmission()).toEqual(submission)
    expect(calls.at(-1)).toMatchObject({ method: 'GET', url: LAST_SUBMISSION_URL })
  })
})
