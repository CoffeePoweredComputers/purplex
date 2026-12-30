"""
Simplified Celery configuration for Purplex.

This is a clean, minimal configuration that removes all the unnecessary
complexity from the original implementation.
"""

import os
import sys

# CRITICAL: Import gevent_setup FIRST to enable monkey-patching
# BUT only when running as a Celery worker, not for Django management commands
_is_celery_worker = (
    "celery" in sys.argv[0]
    or any("celery" in arg for arg in sys.argv)
    or os.environ.get("CELERY_WORKER", "") == "1"
)

if _is_celery_worker:
    from purplex.gevent_setup import *  # noqa: F401, F403
from celery import Celery

# Set default Django settings module for Celery
# This will use the environment variable if it's already set (e.g., from start.sh)
# Otherwise falls back to the default settings
os.environ.setdefault("PURPLEX_ENV", "development")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "purplex.settings")

# Note: Django setup is handled differently to avoid circular imports
# django.setup() is called when the Celery worker starts, not during import

# Create Celery app instance
app = Celery("purplex")

# Configure Celery using Django settings
# All CELERY_* settings in settings.py will be read
app.config_from_object("django.conf:settings", namespace="CELERY")

# Auto-discover tasks from all registered Django apps
app.autodiscover_tasks()

# CRITICAL: Patch psycopg2 for greenlet-aware database connections
# This makes PostgreSQL connections work properly with gevent greenlets
# Only patch when running as Celery worker
if _is_celery_worker:
    try:
        from psycogreen.gevent import patch_psycopg

        patch_psycopg()
        print("✓ psycopg2 patched with psycogreen for greenlet-aware DB connections")
    except ImportError:
        print("⚠ psycogreen not installed - using gevent monkey-patch only")
        print("  Install with: pip install psycogreen")

# Only keys that no CELERY_* Django setting defines belong here. Because of
# config_from_object(..., namespace="CELERY") above, a setting of the same name
# wins over a value given here, so a duplicate would be dead and misleading.
# Set in the settings instead: the task time limits (CELERY_TASK_TIME_LIMIT and
# CELERY_TASK_SOFT_TIME_LIMIT, 1800 s / 1500 s in production), serializers,
# timezone, task_track_started and the production worker prefetch multiplier.
# The broker and result backend are not set here either: Celery reads the
# CELERY_BROKER_URL / CELERY_RESULT_BACKEND environment variables itself and
# otherwise uses the settings of those names in settings/base.py.
# tests/unit/test_settings_hygiene.py enforces this and pins the effective values.
app.conf.update(
    enable_utc=True,
    task_acks_late=True,
    # Simple retry policy
    task_default_retry_delay=30,
    task_max_retries=3,
)

# Periodic tasks schedule
app.conf.beat_schedule = {
    "prune-orphaned-containers": {
        "task": "cleanup.prune_orphaned_containers",
        "schedule": 3600.0,  # Every hour
    },
    "log-pool-metrics": {
        "task": "cleanup.log_pool_metrics",
        "schedule": 900.0,  # Every 15 minutes
    },
    "purge-demo-users": {
        "task": "cleanup.purge_demo_users",
        "schedule": 86400.0,  # Every 24 hours
    },
    "cleanup-expired-data": {
        "task": "purplex.celery_simple.cleanup_expired_data",
        "schedule": 86400.0,  # Every 24 hours
    },
    "send-due-lti-grades": {
        "task": "embed.send_due_lti_grades",
        "schedule": 60.0,  # Every minute
    },
}


@app.task(name="purplex.celery_simple.cleanup_expired_data")
def cleanup_expired_data():
    """Periodic task to enforce data retention policies (GDPR Art. 17)."""
    from django.core.management import call_command

    call_command("cleanup_expired_data")
