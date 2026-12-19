/**
 * SSE session tokens for the main app: exchange the signed-in user's
 * Firebase ID token at /api/auth/sse-token/. Registered in main.ts; the
 * embed page has its own source and never loads Firebase.
 */
import { log } from '../utils/logger';
import { firebaseAuth } from '../firebaseConfig';

export async function firebaseSSETokenSource(): Promise<string | null> {
  if (!firebaseAuth.currentUser) {
    return null;
  }

  try {
    const firebaseToken = await firebaseAuth.currentUser.getIdToken();
    const response = await fetch('/api/auth/sse-token/', {
      method: 'POST',
      headers: {
        'Authorization': `Bearer ${firebaseToken}`,
        'Content-Type': 'application/json'
      }
    });

    if (response.ok) {
      const data = await response.json();
      return data.sse_token;
    } else {
      log.error('Failed to get SSE session token', response.status);
      return null;
    }
  } catch (err) {
    log.error('Failed to get SSE session token', err);
    return null;
  }
}
