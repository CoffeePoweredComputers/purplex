"""
Repository for the audit trail of access to student data.
"""

from typing import Any

from django.contrib.auth.models import User

from purplex.users_app.models import AuditAction, DataAccessAuditLog


class AuditLogRepository:
    """Writes to DataAccessAuditLog."""

    @classmethod
    def record_research_export(
        cls,
        accessor: User,
        ip_address: str,
        student_ids: list[int],
        parameters: dict[str, Any],
        record_count: int,
    ) -> DataAccessAuditLog:
        """Record that ``accessor`` exported research data about ``student_ids``."""
        return DataAccessAuditLog.objects.create(
            accessor=accessor,
            action=AuditAction.EXPORT_RESEARCH,
            target_user_ids=student_ids,
            query_parameters=parameters,
            ip_address=ip_address,
            record_count=record_count,
        )
