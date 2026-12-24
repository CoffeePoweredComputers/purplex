/**
 * What a refused probe or Refute test tells the student, translated.
 */
import { EMBED_MESSAGE_KEYS, embedProblemKind } from '../../../../embed/embedErrors'
import { resolveApiError } from '../../../../utils/errorResolver'

interface RequestError {
  response?: { data?: { code?: unknown } }
}

export function requestErrorText(
  error: unknown,
  fallbackKey: string,
  t: (key: string, params: Record<string, unknown>) => string,
): string {
  const data = (error as RequestError | null)?.response?.data
  // Demo refusals have the embed's own messages
  if (data?.code === 'demo_limit_reached' || data?.code === 'demo_unavailable') {
    return t(EMBED_MESSAGE_KEYS[embedProblemKind(error)], {})
  }
  return resolveApiError(data, fallbackKey, t)
}
