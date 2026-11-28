"""
Vulture whitelist for Django/DRF false positives.

Vulture cannot trace dynamic calls through Django's ORM, DRF's permissions,
and other framework patterns. This whitelist documents intentionally "unused"
code that is actually used by the framework.

Usage: vulture purplex/ vulture_whitelist.py --min-confidence 80

NOTE: For unused parameters like 'view', 'exc_tb', etc., the Python convention
is to prefix with underscore (_view, _exc_tb). However, DRF and Django require
these exact parameter names in their interfaces. We suppress these via
--ignore-names in the Makefile instead.
"""

# =============================================================================
# Django REST Framework Permission Classes (Mark as used)
# =============================================================================
# DRF dynamically calls these - vulture can't trace the dispatch.

from purplex.users_app.permissions import (
    IsAdmin,
    IsAuthenticated,
    IsCourseInstructor,
    IsInstructor,
    IsInstructorAndOwner,
    IsPrimaryCourseInstructor,
)

# Mark the classes themselves as used (DRF dispatches to these)
IsAuthenticated
IsAdmin
IsInstructor
IsCourseInstructor
IsPrimaryCourseInstructor
IsInstructorAndOwner


# =============================================================================
# Django Context Managers
# =============================================================================
from purplex.problems_app.services.docker_execution_service import (  # noqa: E402
    DockerExecutionService,
)
from purplex.problems_app.services.docker_service_factory import (  # noqa: E402
    SharedDockerServiceContext,
)

DockerExecutionService.__exit__
SharedDockerServiceContext.__exit__


# =============================================================================
# Repository Base Class Methods (Inherited by subclasses)
# =============================================================================
from purplex.problems_app.repositories.base_repository import (  # noqa: E402
    BaseRepository,
)

BaseRepository.get_by_id


# =============================================================================
# Django Management Command Interface
# =============================================================================
# handle() is the entry point called by Django's command framework
# Note: Using string comments instead of _.attr syntax to avoid F821 errors
# Vulture recognizes these patterns:

# Management commands: .handle method
# Celery tasks: .delay and .apply_async methods
