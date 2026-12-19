/**
 * Where SSE session tokens come from. Set once per entry point: main.ts
 * registers the Firebase source, embed-main.ts the embed visitor's. Kept
 * apart from sseService so registering a source does not pull the SSE
 * service into the app's entry chunk.
 */

/** Returns an SSE session token, or null when none can be had. */
export type SSETokenSource = () => Promise<string | null>;

let source: SSETokenSource | null = null;

export function setSSETokenSource(next: SSETokenSource): void {
  source = next;
}

export function getSSETokenSource(): SSETokenSource | null {
  return source;
}
