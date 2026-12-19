"""
Celery tasks for Purplex problems app.

Celery autodiscovery imports this package and nothing else, so every module
that defines a task must be imported here. A task that is only named in
``beat_schedule`` is sent by beat and rejected by the worker as unregistered.
"""

# Periodic maintenance tasks (scheduled in purplex/celery_simple.py)
from .cleanup import log_pool_metrics, prune_orphaned_containers, purge_demo_users

# Import the main pipeline task
from .pipeline import execute_eipl_pipeline

__all__ = [
    "execute_eipl_pipeline",
    "log_pool_metrics",
    "prune_orphaned_containers",
    "purge_demo_users",
]
