/**
 * Token provider of the embed page.
 *
 * The embed page has no cookies and no Firebase. Its only credential is the
 * visitor token from POST /api/embed/session/, kept in memory and in
 * sessionStorage (so a reload in the same tab keeps the same visitor), and
 * sent as `Authorization: Embed <token>` on every API call.
 *
 * - The session starts lazily, on the first call that needs a token.
 * - On a 401 (token expired, embed switched off and on, visitor purged) a new
 *   session is started once and the request retried once. If the visitor had
 *   accepted the notice on this page, the acceptance is recorded again for the
 *   new visitor before the retry.
 * - Storage can throw (blocked third-party storage in an iframe): every read
 *   and write is guarded and the token then lives in memory only.
 */
import axios, { type AxiosError, type AxiosInstance, type InternalAxiosRequestConfig } from 'axios'

export const SESSION_URL = '/api/embed/session/'
export const CONSENT_URL = '/api/embed/consent/'
export const PROBLEM_URL = '/api/embed/problem/'
export const SSE_TOKEN_URL = '/api/auth/sse-token/'
const STORAGE_PREFIX = 'purplex_embed_token:'

interface SessionResponse {
  token: string
  expires_in: number
  problem_slug: string
}

type RetriableConfig = InternalAxiosRequestConfig & { _embedRetried?: boolean }

export interface EmbedSessionOptions {
  publicId: string
  /**
   * The visitor's language (embedLanguage.ts), sent when the session starts:
   * the server keeps it as the visitor's language for AI feedback. Part of
   * the stored token's key, so another language in the same tab is another
   * visitor.
   */
  language?: string
  /** Axios instance to authorise; defaults to the global one. */
  http?: AxiosInstance
  /** Defaults to window.sessionStorage (null when unavailable). */
  storage?: Storage | null
}

export interface EmbedSession {
  /** The current token, starting a session when there is none. */
  token: () => Promise<string>
  /** Record the visitor's acceptance of the notice (AI processing). */
  grantConsent: () => Promise<void>
  /** An SSE session token for the result stream, or null. */
  sseToken: () => Promise<string | null>
  /** Attach the token to every request of the instance and retry 401s once. */
  install: () => () => void
}

function defaultStorage(): Storage | null {
  try {
    return window.sessionStorage
  } catch {
    return null
  }
}

function isSessionRequest(config: { url?: string } | undefined): boolean {
  return config?.url === SESSION_URL
}

export function createEmbedSession(options: EmbedSessionOptions): EmbedSession {
  const http = options.http ?? axios
  const storage = options.storage === undefined ? defaultStorage() : options.storage
  const storageKey =
    STORAGE_PREFIX + options.publicId + (options.language ? `:${options.language}` : '')

  let current: string | null = read()
  let starting: Promise<string> | null = null
  let restarting: Promise<string> | null = null
  let consented = false

  function read(): string | null {
    try {
      return storage?.getItem(storageKey) || null
    } catch {
      return null
    }
  }

  function write(value: string | null): void {
    try {
      if (value) {
        storage?.setItem(storageKey, value)
      } else {
        storage?.removeItem(storageKey)
      }
    } catch {
      // Storage blocked: the token lives in memory only.
    }
  }

  function start(): Promise<string> {
    if (!starting) {
      starting = http
        .post<SessionResponse>(
          SESSION_URL,
          options.language
            ? { public_id: options.publicId, language: options.language }
            : { public_id: options.publicId }
        )
        .then(response => {
          current = response.data.token
          write(current)
          return current
        })
        .finally(() => {
          starting = null
        })
    }
    return starting
  }

  function token(): Promise<string> {
    return current ? Promise.resolve(current) : start()
  }

  /** Replace a rejected token; concurrent 401s share one new session. */
  function restart(rejected: string | null): Promise<string> {
    if (current && current !== rejected) {
      return Promise.resolve(current)
    }
    if (!restarting) {
      current = null
      write(null)
      restarting = start()
        .then(async fresh => {
          if (consented) {
            await http.post(CONSENT_URL, {}, { _embedRetried: true } as Partial<RetriableConfig>)
          }
          return fresh
        })
        .finally(() => {
          restarting = null
        })
    }
    return restarting
  }

  async function grantConsent(): Promise<void> {
    await http.post(CONSENT_URL, {})
    consented = true
  }

  async function sseToken(): Promise<string | null> {
    const response = await http.post<{ sse_token: string }>(SSE_TOKEN_URL, {})
    return response.data?.sse_token ?? null
  }

  function tokenOf(config: RetriableConfig): string | null {
    const header = String(config.headers?.Authorization ?? '')
    return header.startsWith('Embed ') ? header.slice('Embed '.length) : null
  }

  function install(): () => void {
    const requestId = http.interceptors.request.use(async config => {
      if (!isSessionRequest(config)) {
        config.headers.Authorization = `Embed ${await token()}`
      }
      return config
    })
    const responseId = http.interceptors.response.use(
      response => response,
      async (error: AxiosError) => {
        const config = error.config as RetriableConfig | undefined
        if (
          error.response?.status === 401 &&
          config &&
          !config._embedRetried &&
          !isSessionRequest(config)
        ) {
          config._embedRetried = true
          await restart(tokenOf(config))
          return http.request(config)
        }
        throw error
      }
    )
    return () => {
      http.interceptors.request.eject(requestId)
      http.interceptors.response.eject(responseId)
    }
  }

  return { token, grantConsent, sseToken, install }
}
