# Purplex Documentation

Complete documentation for the Purplex educational coding platform.

## Reading Order for New Developers

Start here to get productive quickly:

1. [Project README](../README.md) - Setup instructions and quick start
2. [Architecture Overview](./architecture/ARCHITECTURE.md) - System design and data flows
3. [Problem Types](./architecture/PROBLEM_TYPES.md) - Understanding the 7 activity types
4. [Development Workflow](./development/DEVELOPMENT.md) - Daily workflow and commands
5. [Coding Standards](./development/STANDARDS.md) - Required patterns and conventions

For specific tasks, see the relevant category below.

## Documentation Index (26 files)

### Architecture (3 files)

| Document | Description |
|----------|-------------|
| [ARCHITECTURE.md](./architecture/ARCHITECTURE.md) | System overview, data flows, component structure |
| [POLYMORPHIC_ARCHITECTURE.md](./architecture/POLYMORPHIC_ARCHITECTURE.md) | Polymorphic model design for problem types |
| [PROBLEM_TYPES.md](./architecture/PROBLEM_TYPES.md) | Catalog of all 7 activity types with examples |

### Development (9 files)

| Document | Description |
|----------|-------------|
| [DEVELOPMENT.md](./development/DEVELOPMENT.md) | Development environment setup and workflows |
| [STANDARDS.md](./development/STANDARDS.md) | Coding standards and conventions |
| [PATTERNS.md](./development/PATTERNS.md) | Implementation patterns with code examples |
| [NEW_PROBLEM_TYPE_GUIDE.md](./development/NEW_PROBLEM_TYPE_GUIDE.md) | Step-by-step guide to adding new problem types |
| [AUTHORING_DECLARATIONS.md](./development/AUTHORING_DECLARATIONS.md) | What a problem type and a language declare for the authoring panel |
| [JAVA_C_PROBLEMS.md](./development/JAVA_C_PROBLEMS.md) | Authoring Java and C problems: types, conventions, limits |
| [ADMIN_PANEL_GUIDE.md](./development/ADMIN_PANEL_GUIDE.md) | The authoring panel for problems: its parts, state and rules, and how to add a section |
| [FIELD_NAMING_GUIDE.md](./development/FIELD_NAMING_GUIDE.md) | Database field naming conventions |
| [TESTING_QUICK_REFERENCE.md](./development/TESTING_QUICK_REFERENCE.md) | Testing commands cheatsheet |

### Deployment (4 files)

| Document | Description |
|----------|-------------|
| [DOCKER_DEPLOYMENT.md](./deployment/DOCKER_DEPLOYMENT.md) | Docker Compose production deployment |
| [DEPLOYMENT_CHECKLIST.md](./deployment/DEPLOYMENT_CHECKLIST.md) | Pre-deployment verification checklist |
| [CONFIGURATION.md](./deployment/CONFIGURATION.md) | Environment variables reference (all settings) |
| [CONFIGURATION_MIGRATION_GUIDE.md](./deployment/CONFIGURATION_MIGRATION_GUIDE.md) | Migrating between environments |

### Security (2 files)

| Document | Description |
|----------|-------------|
| [SECURITY.md](./security/SECURITY.md) | Security policies, authentication, code execution |
| [CONFIGURATION_SECURITY_CHECKLIST.md](./security/CONFIGURATION_SECURITY_CHECKLIST.md) | Security configuration checklist |

### Frontend (2 files)

| Document | Description |
|----------|-------------|
| [FRONTEND_COMPONENT_STRUCTURE.md](./frontend/FRONTEND_COMPONENT_STRUCTURE.md) | Vue component architecture for activities |
| [HANDLER_IMPLEMENTATION_DETAILS.md](./frontend/HANDLER_IMPLEMENTATION_DETAILS.md) | Handler pattern implementation details |

### Integrations (4 files)

| Document | Description |
|----------|-------------|
| [EMBED.md](./integrations/EMBED.md) | Embedded problems: how they work, the anonymous demo, runbook |
| [LTI.md](./integrations/LTI.md) | Embeds in Canvas and other LMSs (LTI 1.3) |
| [PRAIRIELEARN.md](./integrations/PRAIRIELEARN.md) | Embeds in PrairieLearn |
| [SPLICE.md](./integrations/SPLICE.md) | Embeds for SPLICE consumers |

### Reference (2 files)

| Document | Description |
|----------|-------------|
| [TESTING.md](./reference/TESTING.md) | Testing strategy and guidelines |
| [TECH_DEBT.md](./reference/TECH_DEBT.md) | Technical debt registry |

### Plans & Roadmap (3 files)

| Document | Description |
|----------|-------------|
| [TODO_MULTILINGUAL.md](./plans/TODO_MULTILINGUAL.md) | i18n implementation checklist |
| [EIPL_FEEDBACK_REDESIGN.md](./plans/EIPL_FEEDBACK_REDESIGN.md) | Feedback panel redesign spec |
| [ACTIVITY_EVENT_LOGGING_PLAN.md](./plans/ACTIVITY_EVENT_LOGGING_PLAN.md) | Activity logging design |

## Quick Links

- [Project README](../README.md) - Setup instructions
- [Environment Example](../.env.example) - Configuration template
- [Makefile](../Makefile) - Available make commands

## External Resources

- [Django Documentation](https://docs.djangoproject.com/)
- [Vue.js Documentation](https://vuejs.org/guide/)
- [Celery Documentation](https://docs.celeryq.dev/)
- [Docker Documentation](https://docs.docker.com/)
- [django-polymorphic Documentation](https://django-polymorphic.readthedocs.io/)
