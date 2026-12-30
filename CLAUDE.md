# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Purplex is an educational coding challenge platform with AI-powered problem generation, real-time Docker-based code execution (Python, Java and C for every problem type that runs code; see `docs/development/JAVA_C_PROBLEMS.md`), and comprehensive progress tracking. It features an EiPL (Explain in Plain Language) submission system and a multi-modal hint system (Variable Fade, Subgoal Highlighting, Suggested Trace).

## Tech Stack

- **Backend**: Django 5.2 + Django REST Framework
- **Frontend**: Vue 3 + TypeScript + Vite (in `purplex/client/`)
- **Database**: PostgreSQL 15
- **Task Queue**: Celery 5.x with Redis broker + gevent workers
- **Auth**: Firebase Authentication (mock in dev)
- **Code Execution**: Docker containers via Docker-in-Docker; one sandbox image, `purplex/sandbox:2` (`python manage.py build_sandbox_image`), runs Python, Java and C
- **AI**: OpenAI SDK (works with any OpenAI-compatible API — OpenAI, Meta Llama, VT ARC, etc.)

## Development Commands

```bash
# Quick start - starts all services (PostgreSQL, Redis, Django, Celery, Vue, Flower)
./start.sh

# Or use Make targets
make dev                    # Start development environment
make stop                   # Stop all services
make migrate                # Run database migrations
make test                   # Run all tests
make test-unit              # Run unit tests only
make test-coverage          # Run with coverage report
make lint                   # Run linters, same as CI (ruff check + ruff format --check + eslint)
make format                 # Format Python code (ruff format + import sorting)
```

### Testing

```bash
pytest                       # All tests
pytest -m unit               # Unit tests only
pytest -m integration        # Integration tests only
pytest -m "not slow"         # Skip slow tests
pytest -k test_name          # Run specific test by name
pytest -m docker_sandbox tests/sandbox  # Real sandbox image (needs Docker + build_sandbox_image)

# Frontend tests
cd purplex/client && yarn test
```

### Manual Service Commands

```bash
# Backend
source env/bin/activate
python manage.py runserver
celery -A purplex.celery_simple worker -l info
celery -A purplex.celery_simple flower  # Monitoring at :5555

# Frontend
cd purplex/client && yarn dev
```

### Docker Development

```bash
COMPOSE_PROFILES=development docker-compose up -d
COMPOSE_PROFILES=development docker-compose build web-dev celery-dev
```

## Architecture

### Django Apps

- `purplex/problems_app/` - Problems, problem sets, courses, hints, test cases, user progress tracking (`models/progress.py`)
- `purplex/submissions/` - Code submissions, execution results, scoring
- `purplex/users_app/` - User management, Firebase integration
- `purplex/embed/` - Embeddable problems (anonymous demo, `DEMO_EMBED_ENABLED`, off by default): `Embed` model, visitor sessions and `Authorization: Embed` tokens, deny-by-default scope middleware, demo caps; runbook in `docs/integrations/EMBED.md`. Identified embeds: PrairieLearn (`PRAIRIELEARN.md`) and LTI 1.3 for Canvas (`LTI_EMBED_ENABLED`, `LTI.md`, same folder)
- `purplex/problems_app/languages/` - Programming language registry (Python, Java, C): signatures, literals, sandbox harnesses. Java/C are enabled by `ENABLED_PROGRAMMING_LANGUAGES`

### Key Patterns

- **Views**: Located in `views/` subdirectories (e.g., `problems_app/views/`)
- **Services**: Business logic in `services/` subdirectories
- **Tasks**: Celery async tasks in `tasks/` subdirectories
- **Repositories**: Data access layer in `repositories/` subdirectories

### API Flow for Submissions

1. User submits code via REST API
2. Validation + authorization checks (course enrollment, problem access)
3. Celery task queued for async execution
4. Code executed in isolated Docker container
5. Results stored, progress updated
6. Frontend receives the result over Server-Sent Events (`sseService`, tracked per problem by `useSubmissionTracking`)

### Oracle Calls (Probeable Code, Probeable Spec, Refute)

Probes and counterexample tests call the instructor's reference solution inside the web request, not through Celery. `OracleService.call` (`problems_app/services/oracle_service.py`) is the only entry point, for all three languages; `tests/unit/test_oracle_architecture.py` fails if another module starts an oracle. `ORACLE_TRANSPORT` chooses where Python oracles run (`docker` or `process`). See "Oracle calls" in `docs/development/JAVA_C_PROBLEMS.md`.

### Frontend Structure (`purplex/client/`)

- Composition API with TypeScript
- Vuex 4 for state management
- Services layer for API calls
- Composables with `use` prefix (e.g., `useSubmissionTracking`)

## Architectural Rules (Partly Enforced)

These rules are reviewed by Copilot and partly tested by `pytest -m architecture` (static AST checks in `tests/unit/`, so they run in CI's unit-test job). A violation the tests detect fails CI and blocks the PR. The tests have known gaps, so a green run does not prove compliance:
- The ORM check only flags `<Model>.objects` on the models listed in `PROTECTED_MODELS` (`tests/unit/test_repository_pattern.py`). Models missing from that list (e.g. `CourseProblemSet`, `DataAccessAuditLog`) are not detected, and some views still call `.objects` on them. Instance `.save()` / `.delete()` calls are not detected either.
- Whitelists are keyed by file basename, not path.
- The consent rule below is not covered by an architecture test.

Follow the rules even where the tests would not catch a violation.

### Three-Layer Separation
- **Views** must not call Django ORM (`Model.objects.*`, `.save()`, `.delete()`). Use service/repository methods.
- **Services** must not call Django ORM directly. Use repository methods. ORM exceptions must be whitelisted in `EXCEPTIONS` in `tests/unit/test_repository_pattern.py`; runtime model imports in `ALLOWED_RUNTIME_MODEL_IMPORTS` in `tests/unit/test_service_isolation.py`.
- **Repositories** centralize all ORM access.

### No bare `except Exception` in views
Views must not swallow exceptions. If a service call should be fire-and-forget, the service must provide a `*_best_effort()` wrapper that handles errors internally.

### Tests use factories, never `Model.objects.create()`
All test data comes from Factory Boy factories in `tests/factories/__init__.py`.

### Consent before behavioral data
`session.*` events require `BEHAVIORAL_TRACKING` consent. Check in the service (defense in depth), not just the view.

### Full review rules
- `.github/instructions/python-backend.instructions.md`
- `.github/instructions/data-models.instructions.md`
- `.github/instructions/tests.instructions.md`

## E2E Test Philosophy

**Tests verify the app — not the other way around.** When an E2E test fails:
1. **First assume the app is broken.** Check the page snapshot / error context to see what actually rendered.
2. **Read the component code** to understand what SHOULD happen.
3. **Use MCP Playwright tools** (`browser_navigate`, `browser_snapshot`, `browser_click`) to manually verify behavior when uncertain.
4. **Fix the app** if the behavior is wrong. Keep the test assertion.
5. **Fix the test** only if the app behavior is confirmed correct and the test expectation was wrong.
6. **Never weaken assertions** (e.g., `toHaveCount(1)` → `toBeGreaterThanOrEqual(0)`) without first confirming the app is behaving correctly.

## Code Conventions

- **Python**: PEP 8, Google-style docstrings, type hints
- **TypeScript**: ESLint configured, Composition API
- **Models**: Singular names, snake_case fields
- **API**: RESTful, JSON, consistent error format

## Environment

Development uses `.env.development` with mock Firebase auth. Key vars:
- `DATABASE_URL` - PostgreSQL connection
- `REDIS_URL` - Redis connection
- `OPENAI_API_KEY` - Required for AI features (any OpenAI-compatible provider)
- `OPENAI_BASE_URL` - Optional: base URL for non-OpenAI providers

## Access Points (Development)

- Frontend: http://localhost:5173
- Django API: http://localhost:8000
- Django Admin: http://localhost:8000/admin
- Flower Monitor: http://localhost:5555
