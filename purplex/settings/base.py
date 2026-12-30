"""
Base Django settings for Purplex.
These settings are shared by all environments (development, production).
Environment-specific settings are in their respective files.
"""

import os
from pathlib import Path

# The one config object. Always import it by this path: importing it as
# ``config.environment`` creates a second module with its own state.
from purplex.config.environment import config

# Build paths inside the project
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# SECURITY WARNING: Secret key is set from environment
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "development-key-change-in-production")

# Debug is controlled by environment
DEBUG = config.debug

# Allowed hosts from environment configuration
ALLOWED_HOSTS = config.allowed_hosts

# Application definition
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third party apps
    "rest_framework",
    "corsheaders",
    "django_celery_beat",  # Celery periodic tasks
    "polymorphic",  # Django polymorphic models
    # django-csp's system checks (csp.E001 fails `manage.py check` if the
    # pre-4.0 CSP_* setting names come back; django-csp 4 ignores them).
    "csp",
    # Our apps
    "purplex.problems_app",
    "purplex.users_app",
    "purplex.submissions",  # New clean submission system
    "purplex.embed",  # Embeddable problems (anonymous demo)
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "csp.middleware.CSPMiddleware",  # Content Security Policy
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "purplex.users_app.middleware.audit_middleware.AuditMiddleware",
    # Deny by default for embed credentials: an "Authorization: Embed" request
    # reaches only the views in purplex/embed/scope.py, for its own problem.
    "purplex.embed.middleware.EmbedScopeMiddleware",
]

ROOT_URLCONF = "purplex.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "purplex.wsgi.application"

# Database configuration from environment
import dj_database_url

# Parse base database configuration
db_config = dj_database_url.parse(
    config.database_url,
    conn_max_age=(
        600 if config.is_production else 60
    ),  # Connection pooling for performance
)

# Add enhanced connection pool settings for high concurrency (1000+ users)
db_config.update(
    {
        "OPTIONS": {
            "connect_timeout": 10,
            # REMOVED: statement_timeout (let PostgreSQL handle it globally)
            # PostgreSQL now has idle_in_transaction_session_timeout=60s to kill zombie transactions
            # This prevents gevent greenlet context switching from creating orphaned locks
            # Note: psycopg2 doesn't support built-in pooling, but these help with connection management
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        },
        # CRITICAL: Connection lifetime and health checks for production scale
        # In production (gunicorn with persistent workers), reuse connections for 10 min.
        # In development (runserver with thread-per-request), close immediately to prevent
        # connection exhaustion — each thread holds its own connection for CONN_MAX_AGE seconds,
        # and under rapid load this saturates PostgreSQL's max_connections.
        "CONN_MAX_AGE": 600 if config.is_production else 0,
        # CRITICAL: Enable connection health checks (Django 4.1+)
        # Validates connections before use to prevent stale connection errors at scale
        "CONN_HEALTH_CHECKS": True,
    }
)

DATABASES = {"default": db_config}

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

# Internationalization
LANGUAGE_CODE = "en"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Supported languages for multilingual UI and AI feedback
LANGUAGES = [
    ("en", "English"),
    ("hi", "Hindi"),
    ("bn", "Bengali"),
    ("te", "Telugu"),
    ("pa", "Punjabi"),
    ("mr", "Marathi"),
    ("kn", "Kannada"),
    ("ta", "Tamil"),
    ("ja", "Japanese"),
    ("zh", "Chinese"),
    ("pt", "Portuguese"),
    ("vi", "Vietnamese"),
    ("th", "Thai"),
    ("es", "Spanish"),
    ("fr", "French"),
    ("de", "German"),
    ("mi", "Māori"),
]

# Path to translation files
LOCALE_PATHS = [
    BASE_DIR / "locale",
]

# Static files (CSS, JavaScript, Images)
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = (
    [
        BASE_DIR / "static",
    ]
    if (BASE_DIR / "static").exists()
    else []
)

# Media files
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# REST Framework configuration
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        # Only answers "Authorization: Embed ..."; returns None for anything
        # else, so Bearer/Token/SSE/service-account auth is unchanged.
        "purplex.embed.authentication.EmbedAuthentication",
        "purplex.users_app.authentication.PurplexAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "purplex.users_app.permissions.IsAuthenticated",
    ],
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    "DEFAULT_PAGINATION_CLASS": "purplex.utils.pagination.StandardPagination",
    "PAGE_SIZE": 100,
    "EXCEPTION_HANDLER": "purplex.utils.exception_handler.custom_exception_handler",
}

# CORS configuration from environment
CORS_ALLOWED_ORIGINS = config.cors_allowed_origins
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = [
    "accept",
    "accept-encoding",
    "authorization",
    "content-type",
    "dnt",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
    "x-service-key",  # For service account authentication
]

# ============================================================================
# REDIS CONFIGURATION
# ============================================================================
# Primary: REDIS_URL (preferred for all environments)
# Fallback: Individual params (REDIS_HOST, REDIS_PORT, REDIS_PASSWORD)
#
# The REDIS_URL is parsed to extract individual components, ensuring
# consistency between URL-based and parameter-based configuration.
#
# Example REDIS_URL: redis://:password@hostname:6379/0
# ============================================================================

from urllib.parse import urlparse

# Check if REDIS_URL is provided
REDIS_URL_ENV = os.environ.get("REDIS_URL", None)

if REDIS_URL_ENV:
    # Parse REDIS_URL to extract components
    _redis_parsed = urlparse(REDIS_URL_ENV)
    REDIS_HOST = _redis_parsed.hostname or "localhost"
    REDIS_PORT = _redis_parsed.port or 6379
    REDIS_PASSWORD = _redis_parsed.password
    REDIS_URL = REDIS_URL_ENV
else:
    # Fallback: Build REDIS_URL from individual parameters
    REDIS_HOST = os.environ.get(
        "REDIS_HOST",
        "redis" if "docker" in os.environ.get("HOSTNAME", "") else "localhost",
    )
    REDIS_PORT = int(os.environ.get("REDIS_PORT", "6379"))
    REDIS_PASSWORD = os.environ.get("REDIS_PASSWORD", None)

    # Construct REDIS_URL for components that need it
    if REDIS_PASSWORD:
        REDIS_URL = f"redis://:{REDIS_PASSWORD}@{REDIS_HOST}:{REDIS_PORT}/0"
    else:
        REDIS_URL = f"redis://{REDIS_HOST}:{REDIS_PORT}/0"

# Log configuration source for debugging
import logging

logger = logging.getLogger(__name__)
if REDIS_URL_ENV:
    logger.debug(f"Redis configured from REDIS_URL: redis://{REDIS_HOST}:{REDIS_PORT}")
else:
    logger.debug(f"Redis configured from individual params: {REDIS_HOST}:{REDIS_PORT}")

# Database of the rate-limit client (purplex/utils/redis_client.py): student
# probe history and counters, rate limits, demo caps, compiled oracles. Kept
# apart from the database in REDIS_URL, which holds pub/sub, Celery and the
# cache. Production has live student data in 2: do not change the default.
REDIS_RATE_LIMIT_DB = config.get_int("REDIS_RATE_LIMIT_DB", 2)

# Celery Configuration
# These two are the fallback when the CELERY_BROKER_URL / CELERY_RESULT_BACKEND
# environment variables are unset: Celery reads those variables itself, then
# these settings. Do not remove them as duplicates of celery_simple.py.
CELERY_BROKER_URL = config.redis_url
CELERY_RESULT_BACKEND = config.redis_url
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = config.celery_task_time_limit
CELERY_TASK_SOFT_TIME_LIMIT = config.celery_task_soft_time_limit

# No CELERY_TASK_ROUTES: every task goes to the default queue ("celery"),
# which the main worker consumes (it runs without -Q). The one exception is
# per call: handlers/base.py::enqueue sends a submission pipeline to
# context["celery_queue"] when set, which is DEMO_CELERY_QUEUE for demo
# visitors. Only the celery-demo worker (-Q demo, config/docker/production.yml)
# consumes that queue; without it running, demo tasks wait in Redis forever.

# Embeddable demo (docs/deployment/CONFIGURATION.md). Off by default: with the
# flag off every embed endpoint refuses and nothing is sent to the demo queue.
DEMO_EMBED_ENABLED = config.get_bool("DEMO_EMBED_ENABLED", False)
# Celery queue for demo visitors' submissions, consumed only by celery-demo.
DEMO_CELERY_QUEUE = config.get("DEMO_CELERY_QUEUE", "demo")
# Demo submissions are refused (503) while more than this many tasks wait in
# the demo queue, so a stopped or swamped demo worker does not strand them.
DEMO_QUEUE_MAX_DEPTH = config.get_int("DEMO_QUEUE_MAX_DEPTH", 50)
# Demo accounts (UserProfile.account_kind="demo") and their data are
# hard-deleted this many days after the account was created (beat task
# cleanup.purge_demo_users, daily).
DEMO_RETENTION_DAYS = config.get_int("DEMO_RETENTION_DAYS", 30)

# Embed visitor tokens ("Authorization: Embed <token>", purplex/embed/): HS256,
# signed with a key derived from EMBED_TOKEN_SECRET, or from SECRET_KEY when
# that is unset, so a token signed for anything else never verifies.
EMBED_TOKEN_SECRET = config.get("EMBED_TOKEN_SECRET", "")
EMBED_TOKEN_TTL_SECONDS = 2 * 60 * 60

# PrairieLearn embeds (docs/integrations/PRAIRIELEARN.md): identified students
# arriving through a signed launch, whose scores Purplex signs for
# PrairieLearn to record. Off by default; needs DEMO_EMBED_ENABLED too (the
# switch for every embed). While off, PrairieLearn launches and tokens are
# refused. Their submissions run on the default queue with the normal limits,
# never on the demo worker or under the demo caps.
PRAIRIELEARN_EMBED_ENABLED = config.get_bool("PRAIRIELEARN_EMBED_ENABLED", False)

# LTI 1.3 embeds (docs/integrations/LTI.md): Purplex as a tool of an LMS such
# as Canvas. Off by default; needs DEMO_EMBED_ENABLED too. While off, LTI
# logins, launches, pages and tokens are refused. Like PrairieLearn students,
# LTI visitors use the default queue and the normal limits.
LTI_EMBED_ENABLED = config.get_bool("LTI_EMBED_ENABLED", False)
# Purplex's own public address, which every address given to a platform starts
# with (launch, key set, embeds). Never taken from the Host header.
LTI_TOOL_BASE_URL = config.get("LTI_TOOL_BASE_URL", "").rstrip("/")
# The tool's RSA private key (PEM, newlines may be written as \n), made with
# `manage.py lti_generate_key`. The same in the web and Celery processes.
LTI_TOOL_PRIVATE_KEY = config.get("LTI_TOOL_PRIVATE_KEY", "")
# Accept platforms on plain http (a local Canvas, the mock platform of the
# tests). Production refuses to start with it on.
LTI_ALLOW_HTTP_PLATFORMS = config.get_bool("LTI_ALLOW_HTTP_PLATFORMS", False)

# Demo caps, counted in Redis (rate-limit client, db 2). A cap that is hit
# answers 429 with code "demo_limit_reached"; if Redis cannot be reached the
# demo refuses (503) instead of running uncounted. Normal users are unaffected.
# The per-IP defaults leave room for one classroom behind a shared address.
DEMO_SESSIONS_PER_IP_PER_HOUR = config.get_int("DEMO_SESSIONS_PER_IP_PER_HOUR", 60)
# All new demo sessions per hour. Each creates a user row, so this bounds row
# growth even when the per-IP cap is evaded.
DEMO_SESSIONS_PER_HOUR = config.get_int("DEMO_SESSIONS_PER_HOUR", 200)
DEMO_SUBMISSIONS_PER_VISITOR = config.get_int("DEMO_SUBMISSIONS_PER_VISITOR", 30)
DEMO_SUBMISSIONS_PER_IP_PER_DAY = config.get_int("DEMO_SUBMISSIONS_PER_IP_PER_DAY", 300)
# All demo submissions per UTC day. Each one may cost real LLM calls, so the
# value cannot be raised above DEMO_DAILY_SUBMISSION_CAP_MAX by configuration.
DEMO_DAILY_SUBMISSION_CAP_MAX = 2000
DEMO_DAILY_SUBMISSION_CAP = config.get_int("DEMO_DAILY_SUBMISSION_CAP", 500)
if not 0 <= DEMO_DAILY_SUBMISSION_CAP <= DEMO_DAILY_SUBMISSION_CAP_MAX:
    raise ValueError(
        f"DEMO_DAILY_SUBMISSION_CAP must be between 0 and "
        f"{DEMO_DAILY_SUBMISSION_CAP_MAX}, not {DEMO_DAILY_SUBMISSION_CAP}"
    )
DEMO_PROBES_PER_VISITOR = config.get_int("DEMO_PROBES_PER_VISITOR", 200)
DEMO_PROBES_PER_IP_PER_DAY = config.get_int("DEMO_PROBES_PER_IP_PER_DAY", 600)
DEMO_DAILY_PROBE_CAP = config.get_int("DEMO_DAILY_PROBE_CAP", 5000)
# Largest answer (raw_input, UTF-8 bytes) a demo visitor may submit.
DEMO_MAX_INPUT_BYTES = config.get_int("DEMO_MAX_INPUT_BYTES", 4096)

# Longest a task's SSE stream stays open (purplex/problems_app/views/sse.py).
# The normal limit matches nginx's proxy_read_timeout for the stream location;
# demo visitors' streams are closed much sooner.
SSE_MAX_STREAM_SECONDS = 3600
DEMO_SSE_MAX_STREAM_SECONDS = config.get_int("DEMO_SSE_MAX_STREAM_SECONDS", 600)

# Which proxy headers get_client_ip trusts (users_app/utils/request_helpers.py,
# docs/deployment/CONFIGURATION.md "Client IP"). "x-forwarded-for" is the
# behaviour before this setting existed (first X-Forwarded-For entry, which a
# client can forge); "none" trusts no header (REMOTE_ADDR only); "cloudflare"
# trusts CF-Connecting-IP only when nginx's real_ip module accepted it.
TRUSTED_PROXY_MODE = config.get("TRUSTED_PROXY_MODE", "x-forwarded-for").strip()
if TRUSTED_PROXY_MODE not in ("x-forwarded-for", "none", "cloudflare"):
    raise ValueError(
        "TRUSTED_PROXY_MODE must be x-forwarded-for, none or cloudflare, "
        f"not {TRUSTED_PROXY_MODE!r}"
    )

# AI Configuration (OpenAI SDK — works with any OpenAI-compatible API)
OPENAI_API_KEY = config.openai_api_key
OPENAI_BASE_URL = config.openai_base_url
GPT_MODEL = os.environ.get("GPT_MODEL", "gpt-4o-mini")

# Firebase Configuration (handled by environment config)
# Firebase configuration is handled directly via environment variables
FIREBASE_CREDENTIALS_PATH = config.firebase_credentials_path

# Firebase Token Settings
# Cache TTL: How long to cache verified Firebase tokens (55 minutes)
# Aligns with frontend refresh schedule (frontend refreshes at T=55min before 1-hour expiry)
FIREBASE_TOKEN_CACHE_TTL = 3300  # 55 minutes in seconds

# Grace Period: Accept recently expired tokens during Firebase API outages (10 minutes)
# Enables graceful degradation when Firebase is temporarily unavailable
# Must match frontend grace period in useTokenRefresh.ts
FIREBASE_GRACE_PERIOD_SECONDS = 600  # 10 minutes in seconds

# Feature Flags
ENABLE_HINTS = config.enable_hints

# Custom settings from environment config
USE_MOCK_FIREBASE = config.use_mock_firebase
USE_MOCK_OPENAI = config.use_mock_openai

# ============================================================================
# DATA RETENTION & PRIVACY CONFIGURATION
# ============================================================================
# Controls for GDPR Art. 5(1)(e) storage limitation, DPDPA Sec. 9,
# and general data lifecycle management.

# Every key here is read by cleanup_expired_data or DataDeletionService;
# tests/unit/test_settings_hygiene.py fails if a key is added that nothing
# reads. Submissions and log files have no automated retention, and inactive
# accounts are only reported, never deleted.
DATA_RETENTION = {
    "PROGRESS_SNAPSHOTS_YEARS": 2,
    "INACTIVE_ACCOUNT_WARNING_MONTHS": 12,
    "DELETION_GRACE_PERIOD_DAYS": 30,
    "AUDIT_LOG_RETENTION_YEARS": 7,  # FERPA requires 3+ years
    "ACTIVITY_EVENTS_YEARS": 3,
}

# Privacy feature flags. Only flags that code reads belong here: an unread
# flag looks like an enforced control.
PRIVACY_ENABLE_AI_CONSENT_GATE = True  # Block AI calls without consent

# Where OracleService runs a Python oracle: "docker" (a sandbox container;
# production) or "process" (a child process of the web worker, for tests and
# development without the sandbox image, and the rollback in production). Java
# and C oracles always run in a sandbox container.
ORACLE_TRANSPORT = config.get("ORACLE_TRANSPORT", "process")

# Limits for one in-request oracle call: probes and refute counterexamples
# (purplex/problems_app/services/oracle_service.py). Every key is read there;
# tests/unit/test_oracle_settings.py fails if one is added that nothing
# reads. MAX_CONCURRENT is per worker process, and each worker has one more slot
# for demo visitors (DEMO_MAX_CONCURRENT in oracle_service.py). CPU_SECONDS and
# MEMORY_MB apply to Python; Java and C calls get the sandbox container's limits.
# In a container TIMEOUT_SECONDS is stretched by its CPU share (half a CPU: twice
# as long), so that CPU_SECONDS can be reached there too.
# With ORACLE_TRANSPORT "docker" the calls use the Docker host's memory. With
# "process", 4 gunicorn workers use at most 4 * (MAX_CONCURRENT + 1) * MEMORY_MB
# of address space, which must fit inside the app container's memory limit
# (3584M in config/docker/production.yml).
PROBE_SANDBOX = {
    "TIMEOUT_SECONDS": 3,
    "CPU_SECONDS": 2,
    "MEMORY_MB": 256,
    "MAX_INPUT_BYTES": 10_000,
    "MAX_CONCURRENT": 2,
    "QUEUE_TIMEOUT_SECONDS": 5,
}

# Programming languages instructors may choose for new problems (registry keys
# from purplex/problems_app/languages/). Python is always enabled. A language
# not listed here is hidden from the language metadata endpoint and rejected
# when a problem would switch to it; this is the release switch for Java and C.
ENABLED_PROGRAMMING_LANGUAGES = config.get_list(
    "ENABLED_PROGRAMMING_LANGUAGES", ["python"]
)

# Limits for the Docker sandbox that runs submitted and AI-generated code
# (purplex/problems_app/services/docker_execution_service.py). Every key here
# is read by DockerExecutionService.__init__; tests/unit/
# test_code_execution_settings.py fails if a key is added that nothing reads.
# The container boundary (no network, read-only root, non-root user, dropped
# capabilities, pids and file-descriptor limits) is hardcoded in the service
# and is not configurable from here.
CODE_EXECUTION = {
    # Per-container resource limits. Defaults differ by environment:
    # development 10s / 512m / 100%, production 5s / 256m / 50%.
    "MAX_EXECUTION_TIME": config.code_exec_max_time,
    "MAX_MEMORY": config.code_exec_max_memory,
    "MAX_CPU_PERCENT": config.code_exec_max_cpu,
    # Java and C only: seconds the compiler may take, on top of
    # MAX_EXECUTION_TIME for running the tests.
    "COMPILE_TIMEOUT": config.get_int("CODE_EXEC_COMPILE_TIMEOUT", 10),
    "DOCKER_IMAGE": config.get("DOCKER_SANDBOX_IMAGE", "purplex/sandbox:2"),
    # Graded submissions (or instructor reference-solution test runs) one user
    # may start per minute. A submission counts once however many sandbox runs
    # it needs: an EiPL submission tests five generated variations.
    "RATE_LIMIT_PER_MINUTE": config.get_int("RATE_LIMIT_SUBMIT_PER_MINUTE", 20),
    # Warm container pool, one pool per process that executes code.
    "POOL_ENABLED": config.get_bool("DOCKER_POOL_ENABLED", True),
    "POOL_SIZE": config.docker_pool_size,  # 5 unless DOCKER_POOL_SIZE is set
    "POOL_HEALTH_CHECK_INTERVAL": config.get_int(
        "DOCKER_POOL_HEALTH_CHECK_INTERVAL", 60
    ),
    "POOL_CONTAINER_MAX_AGE": config.get_int("DOCKER_POOL_CONTAINER_MAX_AGE", 3600),
    # Pre-flight denylist, applied to the code before it reaches the container.
    # It gives students a clear message and keeps noise out of the sandbox; it
    # is NOT the security boundary (a denylist can be evaded), the container is.
    # Top-level module names: `import x`, `import x.y`, `from x import ...`.
    # `sys` is deliberately allowed (sys.maxsize, sys.setrecursionlimit are
    # ordinary in student and AI-generated solutions). `builtins` is blocked
    # because `builtins.open(...)` is an attribute call, which the by-name
    # check on FORBIDDEN_BUILTINS below does not see.
    "FORBIDDEN_IMPORTS": [
        "os",
        "subprocess",
        "socket",
        "requests",
        "urllib",
        "http",
        "ftplib",
        "telnetlib",
        "ssl",
        "pickle",
        "shelve",
        "marshal",
        "importlib",
        "builtins",
    ],
    # Builtins that may not be called by name. chr/ord/hex/oct/bin,
    # bytes/bytearray/memoryview and getattr/hasattr/setattr/dir are
    # deliberately allowed: ordinary solutions use them.
    "FORBIDDEN_BUILTINS": [
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "file",
        "input",
        "raw_input",
        "globals",
        "locals",
        "vars",
        "delattr",
    ],
    "LOG_EXECUTIONS": config.get_bool("LOG_CODE_EXECUTIONS", True),
}
