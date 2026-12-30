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
 *
 * Identified (PrairieLearn, LTI) sessions (`identified: true`): the session
 * starts from the signed launch the host page handed over, or from the
 * one-time code and login state of an LTI launch (`setLaunch`), sent in the
 * request body, never in a URL. A launch is single-use, so the token is kept
 * in memory only (a reload brings a new launch) and a 401 is not retried with
 * a new session: the visitor is told to reload the page.
 */
import type { UnifiedSubmissionResult } from '@/types'
import axios, { type AxiosError, type AxiosInstance, type InternalAxiosRequestConfig } from 'axios'

export const SESSION_URL = '/api/embed/session/'
export const CONSENT_URL = '/api/embed/consent/'
export const PROBLEM_URL = '/api/embed/problem/'
export const LAST_SUBMISSION_URL = '/api/embed/last-submission/'
export const SCORE_URL = '/api/embed/score/'
export const LTI_GRADE_URL = '/api/embed/lti/grade/'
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
  /** A PrairieLearn or LTI embed: sessions start from a launch. */
  identified?: boolean
}

/** What an identified visitor has decided (GET/POST /api/embed/consent/). */
export interface EmbedConsentStatus {
  ai_processing: { required: boolean; granted: boolean }
  research_use: { granted: boolean; decided: boolean }
}

export interface EmbedConsentChoices {
  ai_processing?: boolean
  research_use?: boolean
}

/** Where the visitor's grade in the course site is (GET /api/embed/lti/grade/). */
export interface LtiGrade {
  state: 'preview' | 'unavailable' | 'none' | 'sending' | 'sent' | 'retrying' | 'failed'
  /** What the course site has, 0-100. */
  score: number | null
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
  /**
   * Identified sessions: the signed launch from the host page; or an LTI
   * launch's code, with the login state if the platform kept it.
   */
  setLaunch: (launch: string, state?: string) => void
  /** Identified sessions: the visitor's consent decisions. */
  consentStatus: () => Promise<EmbedConsentStatus>
  /** Identified sessions: record the visitor's answers on the consent screen. */
  recordConsent: (choices: EmbedConsentChoices) => Promise<EmbedConsentStatus>
  /** Identified sessions: the student's last graded submission here, or null. */
  lastSubmission: () => Promise<UnifiedSubmissionResult | null>
  /** Identified sessions: the signed score of one graded submission, or null. */
  scoreToken: (submissionId: string) => Promise<string | null>
  /** LTI sessions: whether the course site has the grade. */
  ltiGrade: () => Promise<LtiGrade>
}

/** Raised when an identified session is needed before the launch arrived. */
export class MissingLaunchError extends Error {
  constructor() {
    super('No launch from the host page')
    this.name = 'MissingLaunchError'
  }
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
  const identified = options.identified === true
  // An identified token is tied to one launch: never kept across reloads.
  const storage = identified
    ? null
    : options.storage === undefined
      ? defaultStorage()
      : options.storage
  const storageKey =
    STORAGE_PREFIX + options.publicId + (options.language ? `:${options.language}` : '')

  let current: string | null = read()
  let starting: Promise<string> | null = null
  let restarting: Promise<string> | null = null
  let consented = false
  let launch: { launch: string; state?: string } | null = null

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
      const body: Record<string, string> = { public_id: options.publicId }
      if (options.language) {
        body.language = options.language
      }
      if (identified) {
        if (!launch) {
          return Promise.reject(new MissingLaunchError())
        }
        // Single-use: never sent twice.
        Object.assign(body, launch)
        launch = null
      }
      starting = http
        .post<SessionResponse>(SESSION_URL, body)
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
          !identified &&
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

  function setLaunch(value: string, state?: string): void {
    if (!current && !starting) {
      launch = { launch: value, ...(state ? { state } : {}) }
    }
  }

  async function consentStatus(): Promise<EmbedConsentStatus> {
    const response = await http.get<EmbedConsentStatus>(CONSENT_URL)
    return response.data
  }

  async function recordConsent(choices: EmbedConsentChoices): Promise<EmbedConsentStatus> {
    const response = await http.post<EmbedConsentStatus>(CONSENT_URL, choices)
    return response.data
  }

  async function lastSubmission(): Promise<UnifiedSubmissionResult | null> {
    const response = await http.get<{ submission: UnifiedSubmissionResult | null }>(
      LAST_SUBMISSION_URL
    )
    return response.data?.submission ?? null
  }

  async function scoreToken(submissionId: string): Promise<string | null> {
    const response = await http.post<{ score_token?: string }>(SCORE_URL, {
      submission_id: submissionId,
    })
    return response.data?.score_token ?? null
  }

  async function ltiGrade(): Promise<LtiGrade> {
    const response = await http.get<LtiGrade>(LTI_GRADE_URL)
    return response.data
  }

  return {
    token,
    grantConsent,
    sseToken,
    install,
    setLaunch,
    consentStatus,
    recordConsent,
    lastSubmission,
    scoreToken,
    ltiGrade,
  }
}
