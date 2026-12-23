import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto';

/**
 * The PrairieLearn launch/score token format (purplex/embed/pl_protocol.py),
 * reimplemented in Node for the pl-mock tests: the test signs launches as
 * the pl-purplex element would and checks score tokens as its grade() would.
 * The key is the development-only one seed_e2e_embeds creates.
 */
export const E2E_PL_KEY_ID = 'e2e-pl-key';
export const E2E_PL_SECRET = 'e2e-only-prairielearn-secret-not-for-production'; // pragma: allowlist secret

const b64url = (raw: Buffer): string => raw.toString('base64url');

function key(label: string): Buffer {
  return createHmac('sha256', Buffer.from(E2E_PL_SECRET, 'utf8')).update(label).digest();
}

/** JSON with sorted keys and no spaces, as Python's json.dumps(sort_keys=True). */
function canonical(claims: Record<string, unknown>): string {
  const sorted: Record<string, unknown> = {};
  for (const name of Object.keys(claims).sort()) {
    sorted[name] = claims[name];
  }
  return JSON.stringify(sorted);
}

export interface LaunchFields {
  embed: string;
  uid: string;
  variant: string;
  question?: string;
  course_instance?: string;
  assessment?: string;
}

export function signLaunch(fields: LaunchFields): string {
  const iat = Math.floor(Date.now() / 1000);
  const claims = {
    v: 1,
    kid: E2E_PL_KEY_ID,
    question: '',
    course_instance: '',
    assessment: '',
    ...fields,
    nonce: b64url(randomBytes(16)),
    iat,
    exp: iat + 300,
  };
  const body = b64url(Buffer.from(canonical(claims), 'utf8'));
  const mac = createHmac('sha256', key('purplex.pl.launch.v1')).update(`pxl1.${body}`).digest();
  return `pxl1.${body}.${b64url(mac)}`;
}

/** Claims of a score token whose MAC is genuine, else throws. */
export function verifyScore(token: string): Record<string, unknown> {
  const [prefix, body, mac] = token.split('.');
  if (prefix !== 'pxs1' || !body || !mac) {
    throw new Error('not a score token');
  }
  const expected = createHmac('sha256', key('purplex.pl.score.v1')).update(`pxs1.${body}`).digest();
  const given = Buffer.from(mac, 'base64url');
  if (given.length !== expected.length || !timingSafeEqual(given, expected)) {
    throw new Error('bad signature');
  }
  return JSON.parse(Buffer.from(body, 'base64url').toString('utf8'));
}
