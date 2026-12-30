# Purplex Configuration Guide

Complete guide to all environment variables used by Purplex. All configuration is managed through environment variables and validated by `purplex/config/environment.py`.

## Table of Contents

1. [Quick Start](#quick-start)
2. [Environment Files](#environment-files)
3. [Variable Reference](#variable-reference)
4. [Security Best Practices](#security-best-practices)
5. [Deployment Validation](#deployment-validation)
6. [Common Configurations](#common-configurations)

---

## Quick Start

### Development Setup

```bash
# Copy development environment file
cp .env.development .env

# OR source it directly
export $(cat .env.development | grep -v '^#' | xargs)

# Start development server
./start.sh
```

### Production Setup

```bash
# Copy template and fill in values
cp .env.production.template .env.production

# Edit with your actual values
nano .env.production

# Validate configuration
export PURPLEX_ENV=production
export $(cat .env.production | grep -v '^#' | xargs)
python manage.py check --deploy

# Deploy with Docker Compose
docker-compose -f docker-compose.yml up -d
```

---

## Environment Files

| File | Purpose | Committed to Git? | Usage |
|------|---------|-------------------|-------|
| `.env.development` | Safe development defaults | Yes | Local development |
| `.env.production.template` | Production template | Yes | Template only |
| `.env.production` | Actual production config | **NO** | Production deployment |
| `.env.example` | Minimal example (legacy) | Yes | Basic reference |

**Security Rule**: Never commit files containing actual secrets (API keys, passwords, etc.)

---

## Variable Reference

### Core Environment

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `PURPLEX_ENV` | Yes | `development` | Environment: `development` or `production` |

**Validation**: Must be one of the two allowed values; anything else stops the process at start-up with `Invalid PURPLEX_ENV value`. Determines which settings module is loaded (`purplex/settings/development.py` or `purplex/settings/production.py`) and activates environment-specific defaults.

**There is no `staging` environment.** A staging or pre-production deployment runs with `PURPLEX_ENV=production` and its own values for the variables below (database, Redis, hosts, Sentry environment), so that it exercises the same settings module as production.

---

### Django Core Settings

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DJANGO_SECRET_KEY` | Yes (prod) | Dev: `dev-secret-key-...` | Django cryptographic signing key |
| `DJANGO_DEBUG` | No | Dev: `true`, Prod: `false` | Enable debug mode (MUST be false in production) |
| `DJANGO_ALLOWED_HOSTS` | Yes (prod) | Dev: `*`, Prod: required | Comma-separated list of allowed hostnames |
| `SERVER_URL` | No | None | **Not read by the backend today.** `admin_views.py` looks up a `SERVER_URL` Django setting to build problem-set icon URLs, but no settings module defines it from this variable, so the fallback `http://localhost:8000` is always used (issue #199) |

**Security Notes**:
- `DJANGO_SECRET_KEY`: Generate with `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`
- `DJANGO_ALLOWED_HOSTS`: In production, NEVER use `*`. Must list actual domains/IPs.
- `DJANGO_DEBUG`: Validation fails if `true` in production

---

### Database Configuration

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DATABASE_URL` | Yes (prod) | Dev: Local PostgreSQL | Full PostgreSQL connection string |

Connection reuse is not configurable from the environment: `purplex/settings/base.py` sets `CONN_MAX_AGE` to 600 seconds in production and 0 in development, and there is no connection-pool-size setting.

**Format**: `postgresql://username:password@host:port/database` <!-- pragma: allowlist secret -->

**Examples**:
- Development: `postgresql://purplex_user:devpass@localhost:5432/purplex_dev` <!-- pragma: allowlist secret -->
- AWS RDS: `postgresql://purplex_user:STRONG_PASSWORD@purplex-db.abc123.us-east-1.rds.amazonaws.com:5432/purplex_prod` <!-- pragma: allowlist secret -->
- Docker: `postgresql://purplex_user:password@postgres:5432/purplex_prod` <!-- pragma: allowlist secret -->

---

### Redis Configuration

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `REDIS_URL` | Yes (prod) | Dev: `redis://localhost:6379/0` | Full Redis connection string |
| `REDIS_HOST` | No | Derived from `REDIS_URL` | Redis hostname |
| `REDIS_PORT` | No | `6379` | Redis port |
| `REDIS_RATE_LIMIT_DB` | No | `2` | Database for probe history and counters, rate limits, demo caps and compiled oracles. The database in `REDIS_URL` does not apply to these. Changing it on a running deployment leaves the existing data behind |

**Format**: `redis://host:port/database`

**Examples**:
- Development: `redis://localhost:6379/0`
- AWS ElastiCache: `redis://purplex-redis.abc123.cache.amazonaws.com:6379/0`
- Docker: `redis://redis:6379/0`

**Note**: Unless `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` are set, Celery uses `REDIS_URL` (same database) for both the broker and the results. The `.env.example` template sets them to databases 1/2 to keep database 0 separate for caching. The Redis memory limit is set on the Redis server (see the compose files), not through an application variable.

---

### Celery Configuration

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `CELERY_BROKER_URL` | No | Same as `REDIS_URL` | Message broker URL. Read by Celery itself from the environment |
| `CELERY_RESULT_BACKEND` | No | Same as `REDIS_URL` | Result backend URL. Read by Celery itself from the environment |
| `CELERY_TASK_TIME_LIMIT` | No | Dev: `300`, Prod: `1800` | Hard task timeout in seconds |
| `CELERY_TASK_SOFT_TIME_LIMIT` | No | Dev: `240`, Prod: `1500` | Soft task timeout in seconds |
| `CELERY_MAX_TASKS_PER_CHILD` | No | `1000` | Max tasks per worker before restart |
| `CELERY_EAGER` | No | `false` | Run tasks synchronously (dev only) |

**Worker Count**: Set via Docker Compose `CELERY_WORKERS` environment variable

#### Demo queue (embedded demo)

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DEMO_EMBED_ENABLED` | No | `false` | Feature flag for the anonymous embedded demo. While off, every embed endpoint refuses and nothing is sent to the demo queue |
| `DEMO_CELERY_QUEUE` | No | `demo` | Celery queue for demo visitors' submissions. Must match the `-Q` of the `celery-demo` worker |
| `DEMO_QUEUE_MAX_DEPTH` | No | `50` | Demo submissions are refused (503) while more than this many tasks wait in the demo queue (`LLEN` of the queue's Redis list), or when Redis is unreachable |
| `DEMO_RETENTION_DAYS` | No | `30` | Demo accounts (`account_kind="demo"`) are hard-deleted with their submissions and progress this many days after they were created, by the daily beat task `cleanup.purge_demo_users`. Demo accounts are never in research exports, admin submission lists or instructor analytics |
| `EMBED_TOKEN_SECRET` | No | (derived from `DJANGO_SECRET_KEY`) | Signs embed visitor tokens (HS256, 2 h). Changing it ends every visitor session |
| `PRAIRIELEARN_EMBED_ENABLED` | No | `false` | Feature flag for PrairieLearn embeds (identified students, signed launch and score tokens; [PRAIRIELEARN.md](../integrations/PRAIRIELEARN.md)). Needs `DEMO_EMBED_ENABLED` on as well. While off, PrairieLearn launches, pages and visitor tokens are refused. Their submissions use the default queue and normal limits, never the demo worker or demo caps |
| `LTI_EMBED_ENABLED` | No | `false` | Feature flag for LTI 1.3 embeds (students identified by an LMS such as Canvas; [LTI.md](../integrations/LTI.md)). Needs `DEMO_EMBED_ENABLED` on as well. While off, LTI logins, launches, pages and visitor tokens are refused and no grade is sent. Grades need a Celery worker and beat. Queue and limits as for PrairieLearn |
| `LTI_TOOL_BASE_URL` | With LTI | Dev: `http://localhost:5173`, Prod: none | Purplex's own public address (`https://purplex.org`), used for every address given to a platform and never taken from the request. Production does not start with LTI on and no https address here |
| `LTI_TOOL_PRIVATE_KEY` | With LTI | None | RSA private key (PEM, newlines as `\n`) Purplex signs its own requests to a platform with. `python manage.py lti_generate_key <new file>` writes the whole line. The same for the web and Celery processes. Production does not start with LTI on and no key |
| `LTI_ALLOW_HTTP_PLATFORMS` | No | `false` | Accept platforms on plain http: a local Canvas, the mock platform of the E2E tests. Production does not start with it on |
| `DEMO_SESSIONS_PER_IP_PER_HOUR` | No | `60` | New demo visitor sessions per client IP per hour |
| `DEMO_SESSIONS_PER_HOUR` | No | `200` | All new demo visitor sessions per hour. Each session creates a user row, so this bounds row growth whatever the client IP |
| `DEMO_SUBMISSIONS_PER_VISITOR` | No | `30` | Submissions per demo visitor |
| `DEMO_SUBMISSIONS_PER_IP_PER_DAY` | No | `300` | Demo submissions per client IP per UTC day |
| `DEMO_DAILY_SUBMISSION_CAP` | No | `500` | All demo submissions per UTC day (Redis key `demo:subs:<date>`, counted before the submission row is created). Values above 2,000 stop the app from starting |
| `DEMO_PROBES_PER_VISITOR` | No | `200` | Probes per demo visitor |
| `DEMO_PROBES_PER_IP_PER_DAY` | No | `600` | Demo probes per client IP per UTC day |
| `DEMO_DAILY_PROBE_CAP` | No | `5000` | All demo probes (Probeable problems) per UTC day |
| `DEMO_MAX_INPUT_BYTES` | No | `4096` | Largest answer a demo visitor may submit |
| `DEMO_SSE_MAX_STREAM_SECONDS` | No | `600` | A demo visitor's result stream closes after this long (other users: 3,600 s) |

The caps are counted in Redis (the rate-limit database, `REDIS_RATE_LIMIT_DB`) whatever `RATE_LIMIT_ENABLED` says. A cap that is hit answers 429 with code `demo_limit_reached`; if Redis cannot be reached, demo requests are refused with 503 (`demo_unavailable`). A refused request counts against no cap, so a visitor or address over its own cap cannot use up the shared daily caps. Per-IP caps rely on the client IP (`TRUSTED_PROXY_MODE`, below) and count IPv6 addresses per /64. Production refuses to start with `DEMO_EMBED_ENABLED` on and `TRUSTED_PROXY_MODE=x-forwarded-for`. Demo probes run the oracle in the app container in their own pool of one slot per gunicorn worker, never in the slots enrolled students use. Embeds are created and switched off in the Django admin (`/django-admin/embed/embed/`); a demo embed needs a problem set containing its problem, because every submission row is recorded under a problem set.

Every task goes to the default queue `celery`, which the main `celery` worker consumes (it runs without `-Q`). Only demo submissions go elsewhere: the submission handlers send them to `DEMO_CELERY_QUEUE`, consumed only by the `celery-demo` worker (`-Q demo -n demo@%h`) in `config/docker/production.yml`. That worker uses its own Docker daemon `dind-demo` and sets tighter sandbox limits through the same variables as the main worker: `DOCKER_POOL_SIZE=2`, `CODE_EXEC_MAX_TIME=3`, `CODE_EXEC_MAX_MEMORY=128m`, `CODE_EXEC_MAX_CPU=25`, `RATE_LIMIT_SUBMIT_PER_MINUTE=6`, and task limits of 300 s / 240 s. If the demo worker is not running, demo tasks wait in Redis until the depth guard starts refusing new ones. The sandbox image must exist in `dind-demo` too: after the main site is up, CD starts `dind-demo`, runs `build_sandbox_image` with `DOCKER_HOST=tcp://dind-demo:2375`, then starts `celery-demo`, in a step that is allowed to fail so the demo can never keep the main site down.

---

### External Services

#### Firebase Authentication

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `USE_MOCK_FIREBASE` | No | Dev: `true`, Prod: `false` | Use mock Firebase (dev only) |
| `FIREBASE_CREDENTIALS_PATH` | Yes (prod) | None | Path to Firebase service account JSON |

**Production Setup**:
1. Download service account JSON from Firebase Console
2. Upload to server (e.g., `/app/firebase-credentials.json`)
3. Set `FIREBASE_CREDENTIALS_PATH=/app/firebase-credentials.json`
4. Ensure file is NOT in version control

**Validation**: Production fails if `USE_MOCK_FIREBASE=true`

#### AI Configuration

Uses the OpenAI Python SDK, which works with any OpenAI-compatible API endpoint.

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `USE_MOCK_OPENAI` | No | `false` | Use mock AI (dev/testing only) |
| `OPENAI_API_KEY` | Yes (prod) | None | API key for your provider |
| `OPENAI_BASE_URL` | No | None (`api.openai.com`) | Custom base URL for non-OpenAI providers |
| `GPT_MODEL` | No | `gpt-4o-mini` | Model name (must exist at your provider) |

**Validation**: Production fails if `USE_MOCK_OPENAI=true` or `OPENAI_API_KEY` is missing.

**Compatible providers**:

| Provider | `OPENAI_BASE_URL` | Get API Key |
|----------|-------------------|-------------|
| OpenAI | *(leave unset)* | https://platform.openai.com/api-keys |
| Virginia Tech ARC | `https://llm-api.arc.vt.edu/api/v1/` | https://llm.arc.vt.edu (free for VT users) |
| Meta Llama | `https://api.llama.com/compat/v1/` | https://www.llama.com/ |

---

### Security Settings

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `SECURE_SSL_REDIRECT` | No | Dev: `false`, Prod: `true` (code default) | Redirect HTTP to HTTPS |
| `SESSION_COOKIE_SECURE` | No | Dev: `false`, Prod: `true` (code default) | Require HTTPS for session cookies |
| `CSRF_COOKIE_SECURE` | No | Dev: `false`, Prod: `true` (code default) | Require HTTPS for CSRF cookies |
| `ENFORCE_SSL_IN_PRODUCTION` | No | `false` | Fail validation if SSL not configured |

**Note**: While the code defaults SSL settings to `true` in production, the `.env.production.template` sets them to `false` to support HTTP deployments. Override to `true` when using HTTPS.

**IMPORTANT**: If deploying with HTTP (not recommended), set SSL settings to `false`:
```bash
SECURE_SSL_REDIRECT=false
SESSION_COOKIE_SECURE=false
CSRF_COOKIE_SECURE=false
ENFORCE_SSL_IN_PRODUCTION=false
```

**RECOMMENDED**: Use HTTPS in production with Let's Encrypt or AWS Certificate Manager

---

### Network Configuration

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `CORS_ALLOWED_ORIGINS` | Yes (prod) | Dev: localhost URLs | Comma-separated allowed CORS origins |
| `CSRF_TRUSTED_ORIGINS` | Yes (prod) | None | Comma-separated trusted origins for CSRF |

**Examples**:
```bash
# Development
CORS_ALLOWED_ORIGINS=http://localhost:5173,http://localhost:3000
CSRF_TRUSTED_ORIGINS=http://localhost:5173,http://localhost:8000

# Production with HTTPS
CORS_ALLOWED_ORIGINS=https://purplex.example.com,https://www.purplex.example.com
CSRF_TRUSTED_ORIGINS=https://purplex.example.com,https://api.purplex.example.com

# Production with HTTP (not recommended)
CORS_ALLOWED_ORIGINS=http://purplex.example.com
CSRF_TRUSTED_ORIGINS=http://purplex.example.com
```

#### Client IP

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `TRUSTED_PROXY_MODE` | No | `x-forwarded-for` | Which proxy headers decide a request's client IP (auth-failure lockout, service-account rate limit, audit and consent records, and the embed's per-IP caps). `x-forwarded-for`: first `X-Forwarded-For` entry, as before this setting existed; any client can forge it. `none`: `REMOTE_ADDR` only; behind nginx that is nginx's address, so every client shares one IP and one client's failed logins lock everyone out. `cloudflare`: the `X-Real-IP` nginx sets, which is `CF-Connecting-IP` only when nginx's real_ip module accepted it |

The client IP is only as good as the proxy chain. Production's chain, checked
on the server on 2026-12-19:

1. `purplex.org` is proxied by Cloudflare.
2. An nginx on the host listens on the public `:443` (it also serves the lab
   site; its config is `nginx-configs/purplex.conf` in the `ascend3-lab-site`
   repository) and forwards to the nginx container, which is published on
   `127.0.0.1:8080` and `127.0.0.1:8443` only (`config/docker/production.yml`).
   The container therefore sees the host nginx (the Docker network gateway)
   as its peer, never Cloudflare.
3. The host's `:443` is reachable without going through Cloudflare, so the
   host nginx must decide the address: it takes `CF-Connecting-IP` from
   Cloudflare's ranges only (`real_ip` in its `purplex.org` server block) and
   forwards `CF-Connecting-IP $remote_addr`, overwriting whatever the client
   sent. A direct visitor gets their own connection address.

The container side is `nginx/sites-available/cloudflare-real-ip.conf`,
included from `nginx/nginx.conf`: it believes `CF-Connecting-IP` from the host
nginx (the private range `172.16.0.0/12`) and from Cloudflare's ranges. It is
only safe together with point 3; on a server whose forwarder passes a client's
`CF-Connecting-IP` through unchanged, remove the include.

With both in place:

1. Set `TRUSTED_PROXY_MODE=cloudflare`.
2. Verify: the container nginx access log's first field shows visitors'
   addresses, not Cloudflare's or the gateway's, and Django logs no
   `CF-Connecting-IP differs from X-Real-IP` warning for ordinary traffic.
3. Re-check Cloudflare's ranges (https://www.cloudflare.com/ips/) in both
   nginx configs from time to time.

The include also changes nginx's own per-IP `limit_req`/`limit_conn` zones,
which without it count the forwarder's address. Do not enable the embedded demo
(`DEMO_EMBED_ENABLED`) before this is done: its per-IP caps depend on it.
Production refuses to start with the demo on and `TRUSTED_PROXY_MODE=x-forwarded-for`.

#### Framing

Every response forbids framing (`X-Frame-Options: DENY` from Django, `SAMEORIGIN`
from nginx), except `/embed/<public_id>/`: Django sends no `X-Frame-Options` and a
`Content-Security-Policy` with `frame-ancestors https:` (plus
`http://localhost:*` and `http://127.0.0.1:*` when `DEBUG`; `https: http:` for
an embed in SPLICE mode, see `docs/integrations/SPLICE.md`; only the origins of
its integration or registration for PrairieLearn and LTI embeds), and nginx serves it
from `location /embed/` without `X-Frame-Options`. The LTI login and launch pages
(`/embed/lti/`) may be framed by the registration's origins once it is known
whose request it is, and by nobody before. No site-wide CSP is sent
(`CONTENT_SECURITY_POLICY` is unset; see the comment in
`purplex/settings/production.py`).

The page itself is the Vite embed entry (`purplex/client/embed.html`), built by
`yarn build` into `dist/embed.html` and `dist/assets/embed-*` (a separate build,
`vite.embed.config.ts`, sharing no chunk with the app). Django answers 503 if
`dist/embed.html` is missing. In development Django serves the source
`embed.html` and the Vite dev server proxies `/embed/` to Django, so open
`http://localhost:5173/embed/<public_id>/`.

---

### Resource Limits

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `FILE_UPLOAD_MAX_MEMORY_SIZE` | No | Dev: `10485760`, Prod: `5242880` | Max file upload size in bytes |
| `DATA_UPLOAD_MAX_MEMORY_SIZE` | No | Same as file upload | Max request body size in bytes |

**Default Sizes**:
- Development: 10MB uploads
- Production: 5MB uploads

Prompt and code length limits are constants in the code (`ProblemValidationService.MAX_PROMPT_LENGTH` / `MAX_CODE_LENGTH` and the per-type handlers), not environment variables.

---

### Code Execution Security

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `CODE_EXEC_MAX_TIME` | No | Dev: `10`, Prod: `5` | Max execution time in seconds |
| `CODE_EXEC_MAX_MEMORY` | No | Dev: `512m`, Prod: `256m` | Max memory for code execution |
| `CODE_EXEC_MAX_CPU` | No | Dev: `100`, Prod: `50` | Max CPU percentage |
| `CODE_EXEC_COMPILE_TIMEOUT` | No | `10` | Java and C only: seconds the compiler may take, on top of `CODE_EXEC_MAX_TIME` |
| `DOCKER_SANDBOX_IMAGE` | No | `purplex/sandbox:2` | Image the sandbox containers run (Python, Java, C). Built from `docker/sandbox` by `python manage.py build_sandbox_image`, which CD runs on every deploy. Bump the tag when the Dockerfile changes |
| `ENABLED_PROGRAMMING_LANGUAGES` | No | `python` | Comma-separated languages instructors may choose for new problems (`python`, `java`, `c`). Python is always enabled. Release switch for Java and C |
| `ORACLE_TRANSPORT` | No | Prod: `docker` | Where Python oracles (Probeable probes, Refute counterexamples) run: `docker`, a sandbox container, or `process`, a child process of the web worker. Setting `process` and restarting the app is the rollback for Python problems; Java and C always use the sandbox. To be removed, see [JAVA_C_PROBLEMS.md](../development/JAVA_C_PROBLEMS.md#oracle-calls) |
| `RATE_LIMIT_SUBMIT_PER_MINUTE` | No | `20` | Graded submissions one user may start per minute. One submission counts once, however many container runs it needs |
| `LOG_CODE_EXECUTIONS` | No | `true` | Write an audit log line (user id, SHA-256 of the code, outcome) for every run |
| `DOCKER_POOL_ENABLED` | No | `true` | Keep a pool of warm containers. `false` creates a fresh container per run |
| `DOCKER_POOL_SIZE` | No | `5` | Number of pre-warmed Docker containers in the pool, per process that executes code. The default is the same in every environment |

Except for `ENABLED_PROGRAMMING_LANGUAGES` and `ORACLE_TRANSPORT`, these variables feed `CODE_EXECUTION` in `purplex/settings/base.py`, which `DockerExecutionService` reads at start-up. They are the only sandbox settings that can be changed from the environment: the network mode, read-only root filesystem, container user, process limit, file-descriptor limit and tmpfs sizes are fixed in code, and the blocked import/builtin lists are edited in `base.py`.

**Security**: All code runs in isolated Docker containers with these hard limits

**Docker Pool Sizing**: Each EiPL submission tests 5 code variations in parallel, so the default pool of 5 serves one EiPL submission entirely from warm containers. A run that finds the pool empty is not refused: it gets a fresh one-off container, which is slower to start. Raise `DOCKER_POOL_SIZE` if concurrent load makes that fallback common (the service counts it as `pool_misses` in its pool metrics). The pool is per process: the Celery worker has one, and each web worker process creates its own the first time it runs an oracle call (a probe or a counterexample) or an instructor tests a reference solution, so the idle container count is the pool size times the number of those processes.

#### Docker Pool Health Monitoring

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DOCKER_POOL_HEALTH_CHECK_INTERVAL` | No | `60` | Seconds between container health checks |
| `DOCKER_POOL_CONTAINER_MAX_AGE` | No | `3600` | Maximum container age in seconds before rotation |

**Health Monitoring Features**:
- **Background Thread**: Checks container pool health every 60 seconds by default
- **Age-Based Rotation**: Containers older than max age are automatically replaced
- **Unhealthy Container Detection**: Non-running containers are removed and replaced
- **Graceful Degradation**: Falls back to one-off containers if Docker daemon fails
- **Metrics Tracking**: Pool size, health checks, rotations, and errors are logged
- **Zero Performance Impact**: Health checks run in daemon thread, don't block execution

**Tuning Recommendations**:
- The defaults (60s interval, 1 hour max age) are the same in every environment
- **Development**: Set a longer interval (120s) and a higher max age (2 hours) for less churn
- **High Load**: Consider interval=30s with larger pool size

**Monitoring**: All health events reported to logs and Sentry (if configured)

---

### Logging Configuration

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DJANGO_LOG_LEVEL` | No | Dev: `INFO` | Level of the `django` logger. Development only: production log levels are fixed in `purplex/settings/production.py` |
| `DJANGO_LOG_FILE` | No | Dev: `logs/django.log`, Prod: `/app/logs/django.log` | Django log file path |
| `ERROR_LOG_FILE` | No | Dev: `logs/errors.log`, Prod: `/app/logs/errors.log` | Error log file path |
| `ACCESS_LOG_FILE` | No | Dev: `logs/access.log`, Prod: `/app/logs/access.log` | Access log file path |
| `LOG_SQL_QUERIES` | No | `false` | Log all SQL queries (very verbose) |

**Log Levels**: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`

---

### Feature Flags

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `ENABLE_HINTS` | No | `true` | Enable hints system |
| `ENABLE_DEBUG_TOOLBAR` | No | `false` | Install Django Debug Toolbar. Development only: production never reads it |
| `SHOW_DEBUG_TOOLBAR` | No | `false` | Actually display the debug toolbar (requires ENABLE_DEBUG_TOOLBAR) |
| `ENABLE_QUERY_LOGGING` | No | `false` | Log SQL queries (development debugging) |
| `ENABLE_REQUEST_LOGGING` | No | Dev: `true`, Prod: `false` | Log HTTP requests |

**Production**: Debug toolbar is always disabled in production regardless of settings

---

### Development-Specific Settings

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `TEST_USER_PASSWORD` | No | `testpass123` | Password for test users in development |
| `LOG_SQL_QUERIES` | No | `false` | Alias for ENABLE_QUERY_LOGGING |

**Note**: These settings only apply in development mode.

---

### Rate Limiting

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `RATE_LIMIT_ENABLED` | No | Prod: `true` | Enable rate limiting |

`RATE_LIMIT_ENABLED` switches the limits in `RateLimitService` on or off. The limits themselves are constants in that class. The only limit that can be tuned from the environment is `RATE_LIMIT_SUBMIT_PER_MINUTE` (see [Code Execution Security](#code-execution-security)).

**Recommendation**: Always enable in production to prevent abuse

---

### Gunicorn Settings (Production)

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `GUNICORN_WORKERS` | No | `2 * CPU + 1` | Number of worker processes |
| `GUNICORN_TIMEOUT` | No | `30` | Worker timeout in seconds |
| `GUNICORN_GRACEFUL_TIMEOUT` | No | `30` | Graceful worker timeout for restart |
| `GUNICORN_WORKER_CLASS` | No | `sync` | Worker class (`sync`, `gevent`, etc.) |
| `GUNICORN_THREADS` | No | `4` | Threads per worker (sync only) |
| `GUNICORN_WORKER_CONNECTIONS` | No | `1000` | Connections per worker (gevent only) |
| `GUNICORN_MAX_REQUESTS` | No | `1000` | Max requests before worker restart |
| `GUNICORN_MAX_REQUESTS_JITTER` | No | `50` | Random jitter added to max requests |
| `GUNICORN_LOG_LEVEL` | No | `info` | Gunicorn log level |
| `GUNICORN_ACCESS_LOG` | No | `/app/logs/access.log` | Access log path |
| `GUNICORN_ERROR_LOG` | No | `/app/logs/error.log` | Error log path |
| `WEB_PORT` | No | `8000` | Port to bind to |
| `CELERY_WORKERS` | No | `4` | Number of Celery worker processes |

**Worker Count Formula**: `2 * CPU_CORES + 1`
- AWS t3.medium (2 vCPUs): 5 workers
- AWS t3.large (2 vCPUs): 5 workers
- AWS c5.xlarge (4 vCPUs): 9 workers

---

### Email Configuration (Optional)

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `EMAIL_BACKEND` | No | Dev: `console`, Prod: `smtp` | Email backend |
| `EMAIL_HOST` | No | `smtp.gmail.com` | SMTP server hostname |
| `EMAIL_PORT` | No | `587` | SMTP server port |
| `EMAIL_USE_TLS` | No | `true` | Use TLS for SMTP |
| `EMAIL_HOST_USER` | No | None | SMTP username |
| `EMAIL_HOST_PASSWORD` | No | None | SMTP password |
| `DEFAULT_FROM_EMAIL` | No | `noreply@purplex.com` | Default sender email |
| `SERVER_EMAIL` | No | `server@purplex.com` | Server error email |
| `ADMIN_EMAIL` | No | None | Admin notification email |

---

### Monitoring (Optional but Recommended)

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `SENTRY_DSN` | No | None | Sentry error tracking DSN |
| `SENTRY_ENVIRONMENT` | No | Dev: `development`, Prod: `production` | Sentry environment name |
| `SENTRY_RELEASE` | No | None | Sentry release version (git commit SHA recommended) |
| `SENTRY_TRACES_SAMPLE_RATE` | No | `0.1` | Percentage of transactions to sample (0.0-1.0) |
| `SENTRY_PROFILES_SAMPLE_RATE` | No | `0.0` | Percentage of profiles to sample (0.0-1.0) |

**Setup**: Create account at https://sentry.io/ and get DSN

**Free Tier Limits**:
- 5,000 error events/month
- 10,000 performance transactions/month
- Unlimited team members

**Configuration**:
```bash
# 1. Sign up at https://sentry.io
# 2. Create new project → Select "Django"
# 3. Copy DSN and add to .env:
SENTRY_DSN=https://your-key@your-org.ingest.sentry.io/your-project-id

# 4. Adjust sampling rates based on traffic:
SENTRY_TRACES_SAMPLE_RATE=0.1  # 10% of transactions
SENTRY_PROFILES_SAMPLE_RATE=0.0  # Disabled (conserve quota)

# 5. Set release via CI/CD (recommended):
SENTRY_RELEASE=$(git rev-parse HEAD)
```

**Custom Sampling Logic**:
Purplex uses intelligent sampling to prioritize critical paths within free tier limits:
- **EiPL submissions**: 100% sampled (always monitored)
- **API endpoints**: 50% sampled
- **Health checks**: 5% sampled
- **Admin pages**: 10% sampled
- **Other requests**: 10% sampled (default)

This ensures critical user-facing operations are always monitored while conserving quota for less important endpoints.

**Health Check Endpoints**:
- `/health/` - Simple text health check (for Nginx/load balancers)
- `/api/health/` - Comprehensive JSON health check (database, cache, Celery)
- `/api/health/ready/` - Kubernetes-style readiness probe
- `/api/health/live/` - Kubernetes-style liveness probe

All health endpoints require **no authentication** and are safe to expose to monitoring services.

---

### AWS-Specific Settings

There is no AWS settings module. `purplex/settings/aws.py` was removed because nothing could load it (settings are selected by `PURPLEX_ENV`, which never selected it), so the `USE_S3`, `USE_RDS`, `RDS_*`, `USE_ELASTICACHE`, `USE_CLOUDWATCH`, `USE_SECRETS_MANAGER`, `USE_SES`, `USE_XRAY`, `AWS_S3_*`, `AWS_STORAGE_BUCKET_NAME` and `INITIAL_DEPLOYMENT` variables it read have no effect. An AWS deployment uses the production settings: point `DATABASE_URL` at RDS and `REDIS_URL` at ElastiCache. `AWS_REGION` is read only by `scripts/load-aws-secrets.sh`, not by the application.

---

## Security Best Practices

### 1. Secret Management

**DO**:
- Use environment variables for all secrets
- Generate unique random values for `DJANGO_SECRET_KEY`
- Store production `.env` files securely (AWS Secrets Manager, encrypted storage)
- Use different secrets for each environment

**DON'T**:
- Commit `.env.production` to version control
- Reuse development secrets in production
- Share secrets via email or chat
- Use weak or obvious passwords

### 2. Production Checklist

Before deploying to production:

```bash
# 1. Validate environment
python manage.py check --deploy

# 2. Check for security issues
python manage.py check --deploy --fail-level WARNING

# 3. Verify configuration
python -c "from purplex.config.environment import config; print(config.get_config_summary())"

# 4. Test database connection
python manage.py migrate --check

# 5. Collect static files
python manage.py collectstatic --noinput

# 6. Run tests
pytest
```

### 3. Configuration Validation

The `environment.py` module validates:
- ✅ Required variables are set
- ✅ No development/test values in production
- ✅ Mock services disabled in production
- ✅ Debug mode is off in production
- ✅ SSL settings match environment
- ✅ Allowed hosts are specific (not wildcard)
- ✅ Weak passwords are rejected

**Validation Failures**: Application will not start if validation fails

---

## Deployment Validation

### Step 1: Basic Validation

```bash
# Set environment
export PURPLEX_ENV=production

# Load environment file
export $(cat .env.production | grep -v '^#' | xargs)

# Run Django checks
python manage.py check --deploy
```

### Step 2: Configuration Review

```bash
# View configuration summary (secrets are hidden)
python -c "from purplex.config.environment import config; print(config.get_config_summary())"
```

Expected output:
```
Purplex Configuration Summary:
  Environment: production
  Debug: False
  Mock Firebase: False
  Mock OpenAI: False
  SSL Redirect: True
  Rate Limiting: True
  Hints: True
  Database: Configured
  Redis: Configured
```

### Step 3: Database Validation

```bash
# Test database connection
python manage.py migrate --check

# Run migrations
python manage.py migrate

# Create superuser
python manage.py createsuperuser
```

### Step 4: Static Files

```bash
# Collect static files
python manage.py collectstatic --noinput

# Verify static files
ls -la staticfiles/
```

### Step 5: Service Tests

```bash
# Test Redis connection
redis-cli -h $REDIS_HOST ping

# Test Celery worker
celery -A purplex.celery_simple inspect ping

# Test OpenAI API (if configured)
python -c "import openai; openai.api_key='$OPENAI_API_KEY'; print(openai.Model.list())"
```

---

## Common Configurations

### Local Development (HTTP)

```bash
PURPLEX_ENV=development
DJANGO_DEBUG=true
USE_MOCK_FIREBASE=true
USE_MOCK_OPENAI=false
DATABASE_URL=postgresql://purplex_user:devpass@localhost:5432/purplex_dev  # pragma: allowlist secret
REDIS_URL=redis://localhost:6379/0

# AI (any OpenAI-compatible API)
OPENAI_API_KEY=your-api-key-here
# OPENAI_BASE_URL=https://llm-api.arc.vt.edu/api/v1/  # optional
```

### Production AWS EC2 (HTTP - Simple)

```bash
PURPLEX_ENV=production
DJANGO_SECRET_KEY=<generated-secret>
DJANGO_DEBUG=false
DJANGO_ALLOWED_HOSTS=54.123.45.67,purplex.example.com
DATABASE_URL=postgresql://purplex_user:STRONG_PASSWORD@postgres:5432/purplex_prod  # pragma: allowlist secret
REDIS_URL=redis://redis:6379/0
FIREBASE_CREDENTIALS_PATH=/app/firebase-credentials.json

# AI (any OpenAI-compatible API)
OPENAI_API_KEY=<your-api-key>
# OPENAI_BASE_URL=  # optional: for non-OpenAI providers

SECURE_SSL_REDIRECT=false
SESSION_COOKIE_SECURE=false
CSRF_COOKIE_SECURE=false
CORS_ALLOWED_ORIGINS=http://54.123.45.67,http://purplex.example.com
```

### Production AWS with RDS & ElastiCache (HTTPS)

```bash
PURPLEX_ENV=production
DJANGO_SECRET_KEY=<generated-secret>
DJANGO_DEBUG=false
DJANGO_ALLOWED_HOSTS=purplex.example.com,www.purplex.example.com
SERVER_URL=https://purplex.example.com
DATABASE_URL=postgresql://purplex_user:STRONG_PASSWORD@purplex-db.abc123.us-east-1.rds.amazonaws.com:5432/purplex_prod  # pragma: allowlist secret
REDIS_URL=redis://purplex-redis.abc123.cache.amazonaws.com:6379/0
FIREBASE_CREDENTIALS_PATH=/app/firebase-credentials.json

# AI
OPENAI_API_KEY=<your-api-key>

SECURE_SSL_REDIRECT=true
SESSION_COOKIE_SECURE=true
CSRF_COOKIE_SECURE=true
ENFORCE_SSL_IN_PRODUCTION=true
CORS_ALLOWED_ORIGINS=https://purplex.example.com,https://www.purplex.example.com
CSRF_TRUSTED_ORIGINS=https://purplex.example.com,https://api.purplex.example.com
RATE_LIMIT_ENABLED=true
```

---

## Common Mistakes to Avoid

### 1. Wildcard Allowed Hosts in Production
```bash
# ❌ WRONG
DJANGO_ALLOWED_HOSTS=*

# ✅ CORRECT
DJANGO_ALLOWED_HOSTS=purplex.example.com,54.123.45.67
```

### 2. Using Development Secret Key
```bash
# ❌ WRONG (contains 'dev')
DJANGO_SECRET_KEY=dev-secret-key-12345

# ✅ CORRECT
DJANGO_SECRET_KEY=uj*8h#kl2jh$lk3j4h5lk2j3h4lkj5h2lk3j4h
```

### 3. Mock Services in Production
```bash
# ❌ WRONG
USE_MOCK_FIREBASE=true

# ✅ CORRECT
USE_MOCK_FIREBASE=false
FIREBASE_CREDENTIALS_PATH=/app/firebase-credentials.json
```

### 4. Missing Protocol in URLs
```bash
# ❌ WRONG
CORS_ALLOWED_ORIGINS=purplex.example.com

# ✅ CORRECT
CORS_ALLOWED_ORIGINS=https://purplex.example.com
```

### 5. Wrong Redis Database for Celery
```bash
# ❌ WRONG (both use same database)
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/0

# ✅ CORRECT (different databases)
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/1
```

### 6. SSL Settings Mismatch
```bash
# ❌ WRONG (SSL redirect enabled but cookies not secure)
SECURE_SSL_REDIRECT=true
SESSION_COOKIE_SECURE=false

# ✅ CORRECT (all SSL settings match)
SECURE_SSL_REDIRECT=true
SESSION_COOKIE_SECURE=true
CSRF_COOKIE_SECURE=true
```

### 7. Insufficient Worker Resources
```bash
# ❌ WRONG (too few workers for production)
GUNICORN_WORKERS=2

# ✅ CORRECT (formula: 2 * CPU + 1)
# For 2 vCPU instance:
GUNICORN_WORKERS=5
```

---

## Troubleshooting

### Configuration Validation Fails

```bash
# Error: "Required configuration missing: DJANGO_SECRET_KEY"
# Solution: Set the variable in .env.production

# Error: "Production cannot use development/test secret key"
# Solution: Generate a new secret key

# Error: "ALLOWED_HOSTS must be properly configured"
# Solution: Set specific domains/IPs, not '*'
```

### Database Connection Fails

```bash
# Check connection string format
echo $DATABASE_URL

# Test direct connection
psql $DATABASE_URL

# Verify host is reachable
ping <database-host>
```

### Redis Connection Fails

```bash
# Check connection string
echo $REDIS_URL

# Test direct connection
redis-cli -h <redis-host> ping

# Check Redis is running
docker ps | grep redis
```

### SSL Issues

```bash
# If not using HTTPS, disable SSL settings:
SECURE_SSL_REDIRECT=false
SESSION_COOKIE_SECURE=false
CSRF_COOKIE_SECURE=false

# If using HTTPS, ensure certificate is valid:
curl -v https://your-domain.com
```

---

## Additional Resources

- Django Settings Documentation: https://docs.djangoproject.com/en/5.0/ref/settings/
- Django Deployment Checklist: https://docs.djangoproject.com/en/5.0/howto/deployment/checklist/
- Gunicorn Configuration: https://docs.gunicorn.org/en/stable/settings.html
- Celery Configuration: https://docs.celeryq.dev/en/stable/userguide/configuration.html
- AWS RDS Guide: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/
- AWS ElastiCache Guide: https://docs.aws.amazon.com/AmazonElastiCache/latest/red-ug/
