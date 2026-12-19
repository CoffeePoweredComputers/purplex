"""
Periodic cleanup tasks for Docker containers and system resources.
"""

import logging
from datetime import datetime, timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from purplex.problems_app.services.docker_service_factory import (
    SharedDockerServiceContext,
)

logger = logging.getLogger(__name__)

# A pool container this old has been abandoned (see _abandoned_after).
ABANDONED_POOL_CONTAINER_AGE = timedelta(hours=24)


def _container_age(container) -> timedelta:
    """Age of a container, from Docker's ISO timestamp (nanoseconds, "Z")."""
    created_at = container.attrs["Created"]
    created_time = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    return timezone.now() - created_time


def _abandoned_after() -> timedelta:
    """Age beyond which no live pool can still be holding a container.

    A live pool rotates its containers once they are older than
    POOL_CONTAINER_MAX_AGE (health check, and on return from a run), so a
    running pool container far beyond that age belongs to a process that died
    without cleaning up. Never less than twice the configured rotation age.
    """
    rotation_age = timedelta(
        seconds=settings.CODE_EXECUTION.get("POOL_CONTAINER_MAX_AGE", 3600)
    )
    return max(ABANDONED_POOL_CONTAINER_AGE, 2 * rotation_age)


@shared_task(
    name="cleanup.prune_orphaned_containers",
    autoretry_for=(Exception,),
    retry_backoff=True,
    max_retries=3,
)
def prune_orphaned_containers():
    """
    Periodic task to clean up orphaned Docker sandbox containers.

    This task runs every hour and removes, among the containers labelled
    purplex-pool=true:
    - exited containers
    - containers created more than 1 hour ago that were never started
    - running containers older than 24 hours (see _abandoned_after): left
      behind by a worker that was killed before it could remove its pool

    It never removes a container a live pool is using: those are running and
    are rotated by their owner long before they reach that age.

    Prevents disk space accumulation from failed cleanups.
    """
    try:
        import docker

        client = docker.from_env()

        removed_count = 0
        error_count = 0

        # Remove exited pool containers
        exited_containers = client.containers.list(
            all=True, filters={"status": "exited", "label": "purplex-pool=true"}
        )

        for container in exited_containers:
            try:
                container.remove(force=True)
                removed_count += 1
                logger.debug(f"Removed exited pool container {container.id[:12]}")
            except Exception as e:
                error_count += 1
                logger.warning(f"Failed to remove container {container.id[:12]}: {e}")

        # Remove created-but-never-started containers
        created_containers = client.containers.list(
            all=True, filters={"status": "created", "label": "purplex-pool=true"}
        )

        for container in created_containers:
            try:
                # Only remove if older than 1 hour
                if _container_age(container) > timedelta(hours=1):
                    container.remove(force=True)
                    removed_count += 1
                    logger.debug(f"Removed stale created container {container.id[:12]}")
            except Exception as e:
                error_count += 1
                logger.warning(
                    f"Failed to remove created container {container.id[:12]}: {e}"
                )

        # Remove running containers that no live pool can still be holding
        abandoned_after = _abandoned_after()
        running_containers = client.containers.list(
            all=True, filters={"status": "running", "label": "purplex-pool=true"}
        )

        for container in running_containers:
            try:
                if _container_age(container) > abandoned_after:
                    container.remove(force=True)
                    removed_count += 1
                    logger.info(f"Removed abandoned pool container {container.id[:12]}")
            except Exception as e:
                error_count += 1
                logger.warning(
                    f"Failed to remove abandoned container {container.id[:12]}: {e}"
                )

        client.close()

        if removed_count > 0:
            logger.info(
                f"Cleanup task: removed {removed_count} orphaned containers, {error_count} errors"
            )
        else:
            logger.debug("Cleanup task: no orphaned containers found")

        return {
            "removed": removed_count,
            "errors": error_count,
            "timestamp": timezone.now().isoformat(),
        }

    except ImportError:
        logger.error("Docker SDK not available, cannot perform cleanup")
        return {"error": "Docker SDK not installed"}
    except Exception as e:
        logger.error(f"Unexpected error during container cleanup: {e}")
        return {"error": str(e)}


@shared_task(name="cleanup.purge_demo_users")
def purge_demo_users():
    """
    Daily task: hard-delete demo accounts older than DEMO_RETENTION_DAYS.

    Each account is purged in its own transaction, so one failure neither
    rolls back nor blocks the others; failures are logged and counted, and
    the next run retries them.
    """
    from purplex.users_app.services.data_deletion_service import (
        DataDeletionService,
    )

    retention_days = settings.DEMO_RETENTION_DAYS
    user_ids = DataDeletionService.get_demo_user_ids_to_purge(retention_days)

    purged = 0
    errors = 0
    for user_id in user_ids:
        try:
            result = DataDeletionService.purge_demo_user(user_id)
        except Exception:
            errors += 1
            logger.exception(f"Failed to purge demo user id={user_id}")
            continue
        if result["status"] == "deleted":
            purged += 1

    if user_ids:
        logger.info(
            f"Demo purge: {purged} purged, {errors} errors "
            f"(retention {retention_days} days)"
        )
    return {"purged": purged, "errors": errors, "retention_days": retention_days}


@shared_task(
    name="cleanup.log_pool_metrics",
    autoretry_for=(Exception,),
    retry_backoff=True,
    max_retries=2,
)
def log_pool_metrics():
    """
    Periodic task to log Docker pool metrics for monitoring.
    Runs every 15 minutes.

    Reads the worker's shared service. A private DockerExecutionService would
    start its own container pool and health-monitor thread on every run.
    """
    try:
        with SharedDockerServiceContext() as service:
            metrics = service.get_pool_metrics()
        logger.info(f"Docker pool metrics: {metrics}")
        return metrics
    except Exception as e:
        logger.error(f"Error getting pool metrics: {e}")
        return {"error": str(e)}
