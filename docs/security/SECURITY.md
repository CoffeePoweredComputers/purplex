# Security Documentation

## Recent Security Enhancements (2024)

### 1. SSE Token Security (CRITICAL - Fixed)
**Previous Issue**: Authentication tokens were exposed in URL query parameters for SSE connections
**Solution Implemented**:
- Created separate SSE session token system with 5-minute TTL
- Added `/api/auth/sse-token/` endpoint for secure token exchange
- Frontend now exchanges Firebase tokens for short-lived SSE tokens
- Tokens stored in Django cache (Redis backend) with automatic expiration
- No more sensitive tokens in URLs, logs, or browser history

### 2. Mock Secret Security (CRITICAL - Fixed)
**Previous Issue**: Hardcoded JWT secret in mock_firebase.py
**Solution Implemented**:
- Secret now loaded from `MOCK_JWT_SECRET` environment variable
- Automatic random generation if not provided
- Runtime check prevents mock system activation in production
- Added to `.env.development` for local configuration

### 3. Service Account Timing Attack Prevention (HIGH - Fixed)
**Previous Issue**: Direct string comparison vulnerable to timing attacks
**Solution Implemented**:
- Using `hmac.compare_digest()` for constant-time comparison
- Added 100ms delay on failed attempts
- Comprehensive audit logging for all service account attempts

### 4. Error Message Sanitization (HIGH - Fixed)
**Previous Issue**: Detailed Firebase errors exposed to clients
**Solution Implemented**:
- All authentication errors now return generic messages
- Detailed errors logged server-side for debugging
- Client receives only safe error codes without internal details

### 5. Rate Limiting & Audit Trail (MEDIUM - Fixed)
**Solution Implemented**:
- Redis-based rate limiting on all authentication endpoints
- Limits: 10 auth attempts/minute, 100/hour per IP
- Service accounts: 5 attempts/minute
- SSE tokens: 20 requests/minute per user
- Exponential backoff for repeated failures
- Comprehensive audit logging for security monitoring

## Authentication Architecture

### Service Layer Pattern
- Single `PurplexAuthentication` class for all endpoints
- `AuthenticationService` centralizes Firebase logic
- Clean separation between authentication and business logic
- No authentication code in views or models

### Token Management
```
Firebase Token (Long-lived, ~1 hour)
    ↓
[Exchange via POST /api/auth/sse-token/]
    ↓
SSE Session Token (5-minute TTL, sliding expiration)
    ↓
[Used for EventSource connections]
```

### SSE Token Extraction
SSE tokens are extracted in this priority order:
1. `X-SSE-Token` header (preferred)
2. `sse_token` query parameter (fallback for EventSource API compatibility)

This is more secure than exposing Firebase tokens because:
- SSE tokens are short-lived (5 minutes vs 1 hour)
- SSE tokens have sliding expiration (refreshed on use)
- SSE tokens can be revoked via DELETE to `/api/auth/sse-token/`

### Rate Limiting Thresholds
- **Regular Authentication**: 10/minute, 100/hour (blocked after 10+ failures)
- **Service Accounts**: 5/minute
- **SSE Token Creation**: 20/minute
- **Failed Attempts**: Exponential backoff based on failure count:
  - 1-3 failures: 60 second lockout
  - 4-6 failures: 5 minute lockout
  - 7-10 failures: 15 minute lockout
  - 11+ failures: 1 hour lockout

## Security Headers
All SSE responses include:
- `Cache-Control: no-cache`
- `X-Accel-Buffering: no`
- CORS headers properly configured

## Environment Variables
Required security-related environment variables:
- `DJANGO_SECRET_KEY`: Must be unique per deployment
- `MOCK_JWT_SECRET`: For development mock authentication
- `SERVICE_ACCOUNT_KEY`: For service-to-service auth
- `PURPLEX_ENV`: Must be 'production' in production

## Best Practices
1. Never expose Firebase tokens in URLs
2. Use SSE session tokens for EventSource connections
3. Monitor authentication logs for suspicious patterns
4. Rotate service account keys regularly
5. Keep rate limiting rules updated based on usage patterns

## Code Execution Security

### Docker-Based Sandboxed Execution (CRITICAL - Implemented)
**Previous Issue**: Direct subprocess execution on host with no isolation
**Solution Implemented**:
- Complete Docker containerization with full isolation
- Network disabled (`network_mode: none`)
- Resource limits: Configurable RAM (production default 256MB), CPU (50%), timeout (5s). Development defaults are 512MB, 100%, 10s.
- Read-only filesystem with minimal tmpfs (10MB /tmp, 1MB /sandbox)
- Non-root user execution (UID 1000)
- All Linux capabilities dropped (`cap_drop: ["ALL"]`)
- A pre-flight denylist rejects obviously dangerous imports and calls with a clear message. It is a convenience, not the security boundary: a denylist can be evaded, so the container limits above are what contain untrusted code.

All of the configurable values live in `CODE_EXECUTION` in `purplex/settings/base.py`. (Until issue #179 they sat in `purplex/settings/security.py`, which nothing imported, so none of them were applied and the denylist was empty.)

### Container Security Configuration
```python
{
    'network_mode': 'none',              # No network access
    'mem_limit': '256m',                  # Memory limit (configurable)
    'memswap_limit': '256m',              # Prevent swap usage
    'cpu_quota': 50000,                   # 50% CPU max (configurable)
    'cpu_period': 100000,                 # 100ms period
    'pids_limit': 50,                     # Process limit
    'read_only': True,                    # Read-only root filesystem
    'privileged': False,                  # Explicit non-privileged mode
    'cap_drop': ['ALL'],                  # Drop all Linux capabilities
    'security_opt': ['no-new-privileges'], # No privilege escalation
    'user': '1000:1000',                  # Non-root user
    'tmpfs': {
        '/tmp': 'size=10M,mode=1777',     # Limited temp space, noexec
        # Working directory, owned by the sandbox user and executable:
        # compiled Java/C jobs write and run their files here
        '/sandbox': 'size=16M,mode=755,exec,uid=1000,gid=1000'
    },
    'ulimits': [{'name': 'nofile', 'soft': 64, 'hard': 64}]  # File descriptor limit
}
```

### Code Validation Rules
Applied by `DockerExecutionService._validate_code` before the code reaches a container.

**Blocked Imports** (`CODE_EXECUTION["FORBIDDEN_IMPORTS"]`, matched on the top-level module of real `import` / `from ... import` statements):
- System: `os`, `subprocess`
- Network: `socket`, `requests`, `urllib`, `http`, `ftplib`, `telnetlib`, `ssl`
- Serialization: `pickle`, `shelve`, `marshal`
- Dynamic: `importlib`, `builtins`

`builtins` is blocked because `import builtins; builtins.open(...)` is an attribute call, which the by-name builtin check below does not see. `sys` is allowed: `sys.maxsize` and `sys.setrecursionlimit` are ordinary in student and AI-generated solutions.

**Blocked Builtins** (`CODE_EXECUTION["FORBIDDEN_BUILTINS"]`, matched on real calls by name):
- Execution: `eval()`, `exec()`, `compile()`, `__import__()`
- File Access: `open()`, `file()`, `input()`, `raw_input()`
- Introspection: `globals()`, `locals()`, `vars()`
- Attribute Access: `delattr()`

`getattr()`, `hasattr()`, `setattr()` and `dir()` are allowed. The lists apply to all code that reaches the sandbox, including the AI-generated variations of an EiPL submission.

Both lists are checked against the parsed syntax tree, so a comment such as "read from input", a string, or an identifier such as `sanitize_input(` is not rejected. Code that does not parse on its own is checked with a stricter substring scan instead.

Ordinary standard-library modules (`math`, `collections`, `itertools`, `functools`, `string`, `re`, `typing`, `dataclasses`, `heapq`, `bisect`, `random`) are allowed, as are `chr`, `ord`, `hex`, `oct`, `bin`, `bytes`, `bytearray` and `memoryview`.

**Additional Suspicious Pattern Detection** (hardcoded, plain substring match anywhere in the code, including comments and strings):
- `exec(`, `eval(`, `compile(`, `globals(`, `locals(`, `vars(`, `__import__`
- `__dict__`, `__class__`, `__bases__`, `__subclasses__`
- `__code__`, `__builtins__`, `__globals__`
- `base64` (encoding bypass attempts)

Because this last list is a substring match, it also rejects `re.compile(...)`.

### Execution Rate Limiting
- One limit: 20 per user per minute, set by `RATE_LIMIT_SUBMIT_PER_MINUTE`. There is no per-hour or per-day execution limit.
- The unit is one submission, not one container run. The grading pipelines charge the submitting student once per submission (`DockerExecutionService.admit_submission`), so an EiPL submission that tests five generated variations costs one. An instructor's "test reference solution" request costs one per request.
- The key is the real user id (`exec_rate:{user_id}:{minute}`), passed explicitly on every call. One student reaching the limit does not affect anyone else.
- A submission refused by the limit is not graded. The pipeline task fails with `ExecutionRateLimitedError` (`error_type` `rate_limited`) before any container run; the student sees a "too many submissions" error and no score, test result or progress is recorded.
- A refusal is expected behaviour and is not reported to Sentry: the pipeline logs it at WARNING (`pipeline refused by the execution rate limit`, with the task and user id) and the tasks list the exception in `throws`. To find refusals, search the logs for that phrase or for `Rate limit exceeded for user`.
- A submission with nothing to run (an EiPL submission for which no variation was generated, or a code submission to a problem with no test cases) is not charged and does not touch Docker.
- Counters are kept in the Django cache (Redis in production) and expire after 60 seconds.
- The submission endpoint has its own, separate request throttle (`ActivitySubmissionView`, 50 requests per user per minute).

### Container Pooling
For performance, containers are pooled and reused:
- Pool size: 5 by default in every environment, set by `DOCKER_POOL_SIZE`. Each process that executes code keeps its own pool. A run that finds the pool empty uses a fresh one-off container.
- `DOCKER_POOL_ENABLED=false` turns pooling off; every run then gets a fresh container.
- Containers are cleaned between executions (tmpfs cleared)
- Health monitoring runs every 60 seconds
- Containers rotated after 1 hour max age
- Containers removed after 3 restart failures

### Security Monitoring
- All executions logged with SHA256 hash of code
- Suspicious pattern detection (system, popen, socket, eval, exec keywords)
- Full audit trail with user ID and timestamps

## Reporting Security Issues
If you discover a security vulnerability, please email security@purplex.com with:
1. Description of the vulnerability
2. Steps to reproduce
3. Potential impact
4. Suggested fix (if any)

Do not create public GitHub issues for security vulnerabilities.
