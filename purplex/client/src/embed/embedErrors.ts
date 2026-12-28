/**
 * What the embed page tells a visitor when a request is refused.
 *
 * The API answers demo refusals with a status and a machine-readable `code`
 * (purplex/embed/services/demo_limits.py): 429 `demo_limit_reached` when a
 * cap is hit, 503 `demo_unavailable` when the demo queue is backed up or
 * Redis is down. PrairieLearn and LTI embeds add 403 `invalid_launch` (the
 * launch did not verify) and 401 (the session ended; it cannot be renewed without a
 * new launch, so the visitor reloads the page).
 */
export type EmbedProblemKind =
  | 'limit'
  | 'unavailable'
  | 'notFound'
  | 'launch'
  | 'expired'
  | 'generic'

/** i18n key of the message for each kind. */
export const EMBED_MESSAGE_KEYS: Record<EmbedProblemKind, string> = {
  limit: 'embed.errors.limit',
  unavailable: 'embed.errors.unavailable',
  notFound: 'embed.errors.notFound',
  launch: 'embed.errors.launch',
  expired: 'embed.errors.expired',
  generic: 'embed.errors.generic',
}

interface ErrorLike {
  response?: { status?: number; data?: { code?: unknown } }
}

export function embedProblemKind(error: unknown): EmbedProblemKind {
  const response = (error as ErrorLike | null)?.response
  const status = response?.status
  const code = response?.data?.code
  if (code === 'demo_limit_reached') {
    return 'limit'
  }
  if (code === 'demo_unavailable' || status === 503 || status === 429) {
    // 429 without the demo code is the per-minute submit rate limit.
    return 'unavailable'
  }
  if (status === 404) {
    return 'notFound'
  }
  if (code === 'invalid_launch') {
    return 'launch'
  }
  if (status === 401) {
    return 'expired'
  }
  return 'generic'
}
