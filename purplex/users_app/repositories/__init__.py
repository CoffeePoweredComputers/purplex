"""
Users app repository module.

This module provides repository classes for data access patterns
following the repository pattern to separate data access logic
from business logic.
"""

from .audit_log_repository import AuditLogRepository
from .consent_repository import ConsentRepository
from .user_profile_repository import UserProfileRepository
from .user_repository import UserRepository

__all__ = [
    "AuditLogRepository",
    "ConsentRepository",
    "UserRepository",
    "UserProfileRepository",
]
