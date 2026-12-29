/**
 * A mock LTI 1.3 platform for e2e/embed/lti.spec.ts and
 * e2e/embed-worker/lti-grade.spec.ts, shaped like Canvas.
 *
 *   node e2e/embed/ltiPlatform.ts        (Node 22.18 or later runs it as it is)
 *
 * Two origins, as with a Canvas hosted by Instructure:
 *
 * - COURSE_ORIGIN, the institution's Canvas: a course page that opens an
 *   embed in an iframe through Purplex's login address and grows the iframe
 *   when asked (lti.frameResize); and the gradebook, which takes scores (AGS).
 * - SSO_ORIGIN, the shared sign-in host (sso.canvaslms.com): authorises the
 *   launch, publishes the key set, gives access tokens to who signs with the
 *   key Purplex publishes, and serves the hidden frame that keeps the tool's
 *   login state (LTI Platform Storage).
 *
 * `python manage.py seed_e2e_embeds` registers it with Purplex. Its key lives
 * as long as the process: after a restart Purplex fetches the new one, at the
 * earliest a minute after it fetched the old one.
 *
 * GET COURSE_ORIGIN/course takes what the page should do (LaunchOptions in
 * e2e/embed/ltiMock.ts). For the tests only, /test/scores?user= lists the
 * scores sent for a person, taken or not, and /test/refuse makes the next ones
 * fail (scoresOf and refuseScores there).
 */
import {
  createHash,
  createPublicKey,
  generateKeyPairSync,
  type KeyObject,
  randomBytes,
  sign,
  verify,
  type webcrypto,
} from 'node:crypto';
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';

const APP_ORIGIN = process.env.LTI_MOCK_APP_ORIGIN ?? 'http://localhost:5173';
const COURSE_PORT = 9002;
const SSO_PORT = 9003;
const COURSE_ORIGIN = `http://127.0.0.1:${COURSE_PORT}`;
const SSO_ORIGIN = `http://127.0.0.1:${SSO_PORT}`;

// As seeded (purplex/embed/management/commands/seed_e2e_embeds.py).
const ISSUER = 'https://canvas.mock.example';
const CLIENT_ID = '10000000000001';
const DEPLOYMENT_ID = '1:mock';

const LOGIN_URL = `${APP_ORIGIN}/embed/lti/login/`;
const LAUNCH_URL = `${APP_ORIGIN}/embed/lti/launch/`;
const TOOL_KEYS_URL = `${APP_ORIGIN}/embed/lti/jwks/`;
const TOKEN_URL = `${SSO_ORIGIN}/token`;
const SCORE_SCOPE = 'https://purl.imsglobal.org/spec/lti-ags/scope/score';
const CANVAS_SUBMISSION = 'https://canvas.instructure.com/lti/submission';
const STORAGE_FRAME = 'post_message_forwarding';
const CLAIM = 'https://purl.imsglobal.org/spec/lti/claim';
const ROLES: Record<string, string> = {
  learner: 'http://purl.imsglobal.org/vocab/lis/v2/membership#Learner',
  instructor: 'http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor',
};

// ─── Keys and tokens ───────────────────────────────────────────────

const newKey = () => generateKeyPairSync('rsa', { modulusLength: 2048 }).privateKey;
const platformKey = newKey();
const someoneElsesKey = newKey();

const publicJwk = createPublicKey(platformKey).export({ format: 'jwk' });
// RFC 7638: a new key has a new ID, so Purplex notices a restart.
const keyId = createHash('sha256')
  .update(JSON.stringify({ e: publicJwk.e, kty: publicJwk.kty, n: publicJwk.n }))
  .digest('base64url');

function signJwt(claims: Record<string, unknown>, key: KeyObject): string {
  const encode = (part: unknown) => Buffer.from(JSON.stringify(part)).toString('base64url');
  const signed = `${encode({ alg: 'RS256', typ: 'JWT', kid: keyId })}.${encode(claims)}`;
  return `${signed}.${sign('RSA-SHA256', Buffer.from(signed), key).toString('base64url')}`;
}

/** What the course page was asked to do; carried through as the login_hint. */
interface Launch {
  user: string;
  embed: string;
  link: string;
  role: string;
  name: string;
  email: string;
  fault: string;
}

function launchClaims(launch: Launch, nonce: string): Record<string, unknown> {
  const now = Math.floor(Date.now() / 1000);
  return {
    iss: ISSUER,
    aud: CLIENT_ID,
    sub: `sub-${launch.user}`,
    iat: now,
    exp: now + 300,
    nonce,
    ...(launch.name ? { name: launch.name } : {}),
    ...(launch.email ? { email: launch.email } : {}),
    [`${CLAIM}/message_type`]: 'LtiResourceLinkRequest',
    [`${CLAIM}/version`]: '1.3.0',
    [`${CLAIM}/deployment_id`]: DEPLOYMENT_ID,
    [`${CLAIM}/target_link_uri`]: `${APP_ORIGIN}/embed/${launch.embed}/?theme=light&lang=en`,
    [`${CLAIM}/resource_link`]: { id: launch.link },
    [`${CLAIM}/roles`]: [ROLES[launch.role]],
    [`${CLAIM}/tool_platform`]: { guid: 'mock', product_family_code: 'canvas' },
    'https://purl.imsglobal.org/spec/lti-ags/claim/endpoint': {
      scope: [SCORE_SCOPE],
      lineitem: `${COURSE_ORIGIN}/api/lti/courses/1/line_items/${launch.link}`,
    },
  };
}

/** Changes that make a launch one Purplex must refuse, by name. */
const CLAIM_FAULTS: Record<string, (claims: Record<string, unknown>) => void> = {
  aud: (claims) => (claims.aud = 'another-tool'),
  expired: (claims) => (claims.exp = Math.floor(Date.now() / 1000) - 600),
  nonce: (claims) => (claims.nonce = 'another-nonce'),
  deployment: (claims) => (claims[`${CLAIM}/deployment_id`] = 'unknown'),
};

/** The form post to Purplex that ends a launch. */
type LaunchPost = { state: string; id_token: string };
const lastPost = new Map<string, LaunchPost>();

/** A state and nonce Purplex gave another browser: the one of an attacker,
 *  who wants the visitor to work under the attacker's account. */
async function loginOfAnotherBrowser(): Promise<{ state: string; nonce: string }> {
  const body = new URLSearchParams({ iss: ISSUER, client_id: CLIENT_ID, login_hint: 'x' });
  const page = await (await fetch(LOGIN_URL, { method: 'POST', body })).text();
  const address = /data-authorize-url="([^"]+)"/.exec(page)?.[1] ?? '';
  const query = new URL(address.replaceAll('&amp;', '&')).searchParams;
  return { state: query.get('state') ?? '', nonce: query.get('nonce') ?? '' };
}

async function launchPost(launch: Launch, state: string, nonce: string): Promise<LaunchPost> {
  if (launch.fault === 'replay') {
    const previous = lastPost.get(launch.user);
    if (!previous) {
      throw new Error('replay: launch this user once before');
    }
    return previous;
  }
  if (launch.fault === 'other-browser') {
    ({ state, nonce } = await loginOfAnotherBrowser());
  }
  const claims = launchClaims(launch, nonce);
  CLAIM_FAULTS[launch.fault]?.(claims);
  const key = launch.fault === 'signature' ? someoneElsesKey : platformKey;
  const post = {
    state: launch.fault === 'state' ? `${state.slice(0, -4)}AAAA` : state,
    id_token: signJwt(claims, key),
  };
  lastPost.set(launch.user, post);
  return post;
}

// ─── Grades ────────────────────────────────────────────────────────

class Refusal extends Error {
  readonly status: number;
  readonly body: unknown;

  constructor(status: number, body: unknown) {
    super(JSON.stringify(body));
    this.status = status;
    this.body = body;
  }
}

const accessTokens = new Set<string>();

interface Jwt {
  header: { kid?: string; alg?: string };
  claims: Record<string, unknown>;
}

function readJwt(token: string): Jwt {
  const [header, claims] = token
    .split('.', 2)
    .map((part) => JSON.parse(Buffer.from(part, 'base64url').toString()));
  return { header, claims };
}

/** The client-credentials grant: an access token for whoever signs the
 *  assertion with the key the tool publishes. */
async function grantToken(form: URLSearchParams): Promise<unknown> {
  const invalid = (why: string) =>
    new Refusal(400, { error: 'invalid_client', error_description: why });
  if (form.get('grant_type') !== 'client_credentials' || form.get('scope') !== SCORE_SCOPE) {
    throw new Refusal(400, { error: 'invalid_request' });
  }
  const assertion = form.get('client_assertion') ?? '';
  const { header, claims } = readJwt(assertion);
  const { keys } = (await (await fetch(TOOL_KEYS_URL)).json()) as {
    keys: (webcrypto.JsonWebKey & { kid: string })[];
  };
  const jwk = keys.find((key) => key.kid === header.kid);
  if (!jwk || header.alg !== 'RS256') {
    throw invalid('unknown key');
  }
  const dot = assertion.lastIndexOf('.');
  const isSigned = verify(
    'RSA-SHA256',
    Buffer.from(assertion.slice(0, dot)),
    createPublicKey({ key: jwk, format: 'jwk' }),
    Buffer.from(assertion.slice(dot + 1), 'base64url'),
  );
  const now = Date.now() / 1000;
  if (!isSigned) {
    throw invalid('bad signature');
  }
  if (claims.iss !== CLIENT_ID || claims.sub !== CLIENT_ID || claims.aud !== TOKEN_URL || !claims.jti) {
    throw invalid('wrong claims');
  }
  if ((claims.exp as number) < now || (claims.iat as number) > now + 60) {
    throw invalid('wrong dates');
  }
  const accessToken = randomBytes(24).toString('base64url');
  accessTokens.add(accessToken);
  return { access_token: accessToken, token_type: 'Bearer', expires_in: 3600, scope: SCORE_SCOPE };
}

type ScoreBody = Record<string, unknown> & {
  userId: string;
  scoreGiven: number;
  timestamp: string;
  submission?: { submittedAt?: string };
};

/** A score that was sent, with the status it was answered with. */
interface ReceivedScore {
  link: string;
  status: number;
  body: ScoreBody;
}
const receivedScores: ReceivedScore[] = [];
const refusals = new Map<string, number[]>();

/** What the gradebook shows for one person and assignment. */
interface GradebookEntry {
  score: number;
  attempts: number;
  submittedAt: string;
  updatedAt: number;
}
const gradebook = new Map<string, GradebookEntry>();

/** POST <line item>/scores, with the rules of Canvas that matter to a tool. */
function takeScore(link: string, request: IncomingMessage, text: string): unknown {
  const token = /^Bearer (.+)$/.exec(request.headers.authorization ?? '')?.[1] ?? '';
  const refuse = (status: number, message: string) =>
    new Refusal(status, { errors: { type: 'error', message } });
  if (!accessTokens.has(token)) {
    throw refuse(401, 'Invalid access token');
  }
  if (request.headers['content-type'] !== 'application/vnd.ims.lis.v1.score+json') {
    throw refuse(415, 'Wrong content type');
  }
  const body = JSON.parse(text) as ScoreBody;
  const key = `${link} ${body.userId}`;
  const entry = gradebook.get(key);
  const moment = Date.parse(body.timestamp);
  const status =
    refusals.get(body.userId)?.shift() ?? (entry && moment <= entry.updatedAt ? 400 : 200);
  receivedScores.push({ link, status, body });
  if (status !== 200) {
    throw refuse(status, 'Refused by the test');
  }
  const extension = body[CANVAS_SUBMISSION] as { new_submission?: boolean } | undefined;
  const submittedAt = body.submission?.submittedAt ?? body.timestamp;
  const isNewAttempt = extension?.new_submission !== false && submittedAt !== entry?.submittedAt;
  gradebook.set(key, {
    score: body.scoreGiven,
    attempts: (entry?.attempts ?? 0) + (isNewAttempt ? 1 : 0),
    submittedAt: isNewAttempt || !entry ? submittedAt : entry.submittedAt,
    updatedAt: moment,
  });
  return { resultUrl: `${COURSE_ORIGIN}/api/lti/courses/1/line_items/${link}/results/1` };
}

// ─── Pages ─────────────────────────────────────────────────────────

const escapeHtml = (text: string) =>
  text.replace(/[&<>"']/g, (character) => `&#${character.charCodeAt(0)};`);

function form(id: string, action: string, target: string, fields: Record<string, string>): string {
  const inputs = Object.entries(fields)
    .map(([name, value]) => `<input type="hidden" name="${name}" value="${escapeHtml(value)}">`)
    .join('');
  return (
    `<form id="${id}" method="post" action="${escapeHtml(action)}" target="${target}">` +
    `${inputs}</form>`
  );
}

/**
 * The course page. `storage`: "yes" (the frame is there from the start),
 * "late" (it loads after the tool's page) or "no" (the platform offers none).
 * `direct`: the iframe shows the embed's address itself, without a launch.
 */
function coursePage(query: URLSearchParams): string {
  const value = (name: string, fallback = '') => query.get(name) ?? fallback;
  const launch: Launch = {
    user: value('user', 'ada'),
    embed: value('embed'),
    link: value('link', value('embed')),
    role: value('role', 'learner'),
    name: value('name'),
    email: value('email'),
    fault: value('fault'),
  };
  const storage = value('storage', 'yes');
  const direct = query.has('direct');
  return `<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Mock course site</title></head>
<body style="color: black; background: white; font-family: sans-serif">
<h1>Assignment</h1>
${storage === 'yes' ? `<iframe name="${STORAGE_FRAME}" src="${SSO_ORIGIN}/storage" hidden></iframe>` : ''}
<iframe id="purplex-embed" name="tool" title="Purplex" width="100%" height="400"
  style="border: 0"></iframe>
${form('launch', LOGIN_URL, 'tool', {
  iss: ISSUER,
  client_id: CLIENT_ID,
  login_hint: Buffer.from(JSON.stringify(launch)).toString('base64url'),
  target_link_uri: `${APP_ORIGIN}/embed/${launch.embed}/`,
  lti_message_hint: 'mock',
  ...(storage === 'no' ? {} : { lti_storage_target: STORAGE_FRAME }),
})}
<script>
  const tool = document.getElementById('purplex-embed');
  window.__host = { subjects: [], messages: [] };
  window.addEventListener('message', (event) => {
    if (event.source !== tool.contentWindow || !event.data) return;
    window.__host.subjects.push(event.data.subject);
    window.__host.messages.push(event.data);
    if (event.data.subject === 'lti.frameResize') tool.height = event.data.height;
  });
  if (${JSON.stringify(storage)} === 'late') {
    setTimeout(() => {
      const frame = document.createElement('iframe');
      frame.name = ${JSON.stringify(STORAGE_FRAME)};
      frame.hidden = true;
      frame.src = ${JSON.stringify(`${SSO_ORIGIN}/storage`)};
      document.body.append(frame);
    }, 600);
  }
  if (${direct}) {
    tool.src = ${JSON.stringify(`${APP_ORIGIN}/embed/`)} + ${JSON.stringify(encodeURIComponent(launch.embed))} + '/?theme=light&lang=en';
  } else {
    // Once the page has loaded: while it reloads, Firefox restores the frame
    // and may drop a form sent into it.
    window.addEventListener('load', () => document.getElementById('launch').submit());
  }
</script>
</body></html>`;
}

/** LTI Platform Storage as Canvas keeps it: one store for all tools, which
 *  counts every value it is sent against 4,096 characters per page load. */
const STORAGE_PAGE = `<!doctype html>
<title>Mock platform storage</title>
<script>
  const store = {};
  let used = 0;
  window.addEventListener('message', (event) => {
    const { subject, message_id, key, value } = event.data ?? {};
    if (subject !== 'lti.put_data' && subject !== 'lti.get_data') return;
    const reply = { subject: subject + '.response', message_id, key };
    if (subject === 'lti.get_data') {
      reply.value = store[key] ?? null;
    } else if (value) {
      const size = key.length + value.length;
      if (used + size > 4096) {
        reply.error = { code: 'storage_exhaustion', message: 'Reached byte limit for tool' };
      } else {
        used += size;
        reply.value = store[key] = value;
      }
    } else if (store[key]) {
      used -= key.length + store[key].length;
      delete store[key];
    }
    event.source.postMessage(reply, event.origin);
  });
</script>`;

// ─── Servers ───────────────────────────────────────────────────────

function send(response: ServerResponse, status: number, type: string, body: string): void {
  response.writeHead(status, { 'Content-Type': type, 'Cache-Control': 'no-store' });
  response.end(body);
}
const html = 'text/html; charset=utf-8';

/** The OIDC authorization endpoint; strict about what the tool must send. */
async function authorize(query: URLSearchParams, response: ServerResponse): Promise<void> {
  const required: Record<string, string> = {
    scope: 'openid',
    response_type: 'id_token',
    response_mode: 'form_post',
    prompt: 'none',
    client_id: CLIENT_ID,
    redirect_uri: LAUNCH_URL,
    lti_message_hint: 'mock',
  };
  const wrong = Object.keys(required).filter((name) => query.get(name) !== required[name]);
  const state = query.get('state');
  const nonce = query.get('nonce');
  if (wrong.length > 0 || !state || !nonce) {
    send(response, 400, 'text/plain', `Bad authorization request: ${wrong.join(', ')}`);
    return;
  }
  const hint = Buffer.from(query.get('login_hint') ?? '', 'base64url').toString();
  const post = await launchPost(JSON.parse(hint) as Launch, state, nonce);
  send(
    response,
    200,
    html,
    `<!doctype html>${form('launch', LAUNCH_URL, '_self', post)}
<script>document.getElementById('launch').submit()</script>`,
  );
}

const json = (response: ServerResponse, status: number, body: unknown) =>
  send(response, status, 'application/json', JSON.stringify(body));

async function readBody(request: IncomingMessage): Promise<string> {
  let body = '';
  for await (const chunk of request) {
    body += String(chunk);
  }
  return body;
}

/** `match`: what the pattern captured of the path. */
type Handler = (
  query: URLSearchParams,
  response: ServerResponse,
  request: IncomingMessage,
  match: string[],
) => void | Promise<void>;

function serve(port: number, routes: [RegExp, Handler][]): void {
  createServer((request: IncomingMessage, response) => {
    const url = new URL(request.url ?? '/', `http://127.0.0.1:${port}`);
    const handle = async () => {
      for (const [path, handler] of routes) {
        const match = path.exec(url.pathname);
        if (match) {
          await handler(url.searchParams, response, request, match.slice(1));
          return;
        }
      }
      send(response, 404, 'text/plain', 'Not found');
    };
    handle().catch((error: unknown) => {
      if (error instanceof Refusal) {
        json(response, error.status, error.body);
        return;
      }
      console.error(`${url.pathname}: ${String(error)}`);
      send(response, 500, 'text/plain', String(error));
    });
  }).listen(port, '127.0.0.1', () => console.log(`Mock LTI platform on 127.0.0.1:${port}`));
}

serve(COURSE_PORT, [
  [/^\/course$/, (query, response) => send(response, 200, html, coursePage(query))],
  [
    /^\/api\/lti\/courses\/1\/line_items\/([^/]+)\/scores$/,
    async (_query, response, request, [link]) =>
      json(response, 200, takeScore(link, request, await readBody(request))),
  ],
  [
    /^\/test\/scores$/,
    (query, response) => {
      const userId = `sub-${query.get('user')}`;
      const entries = [...gradebook].filter(([key]) => key.endsWith(` ${userId}`));
      json(response, 200, {
        received: receivedScores.filter((score) => score.body.userId === userId),
        gradebook: Object.fromEntries(entries.map(([key, entry]) => [key.split(' ')[0], entry])),
      });
    },
  ],
  [
    /^\/test\/refuse$/,
    (query, response) => {
      const statuses = Array<number>(Number(query.get('times'))).fill(Number(query.get('status')));
      refusals.set(`sub-${query.get('user')}`, statuses);
      json(response, 200, {});
    },
  ],
]);
serve(SSO_PORT, [
  [/^\/authorize$/, authorize],
  [
    /^\/token$/,
    async (_query, response, request) =>
      json(response, 200, await grantToken(new URLSearchParams(await readBody(request)))),
  ],
  [/^\/storage$/, (_query, response) => send(response, 200, html, STORAGE_PAGE)],
  [
    /^\/jwks$/,
    (_query, response) =>
      json(response, 200, { keys: [{ ...publicJwk, kid: keyId, alg: 'RS256', use: 'sig' }] }),
  ],
]);
