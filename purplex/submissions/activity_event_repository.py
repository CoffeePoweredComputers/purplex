"""
Repository for ActivityEvent data access.

All ORM operations on ActivityEvent are centralized here.
"""

from collections.abc import Iterator
from datetime import datetime
from typing import TYPE_CHECKING, Any

from django.db.models import Count, Q, QuerySet
from django.db.models.fields.json import KT

from .models import ActivityEvent

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from purplex.problems_app.models import Course


# probe.execute events record the course they were asked in since this
# schema_version: without one, the probe was asked outside any course. Older
# events never recorded it.
PROBE_COURSE_SCHEMA_VERSION = 3


class ActivityEventRepository:
    """Data access layer for ActivityEvent."""

    @classmethod
    def create(cls, event: ActivityEvent) -> ActivityEvent:
        """Persist a prepared (unsaved) ActivityEvent."""
        event.save()
        return event

    @classmethod
    def get_by_idempotency_key(cls, key: str) -> ActivityEvent:
        """Retrieve an event by its idempotency key."""
        return ActivityEvent.objects.get(idempotency_key=key)

    @classmethod
    def count_answered_probes(
        cls,
        user_id: int,
        problem_id: int,
        since: datetime | None,
        *,
        count_default: bool = True,
    ) -> int:
        """Count a user's answered probes of a problem after ``since`` (None: ever).

        ``count_default=False`` leaves out the problem's default question.
        """
        events = ActivityEvent.objects.filter(
            user_id=user_id,
            problem_id=problem_id,
            event_type="probe.execute",
            payload__success=True,
        )
        if since is not None:
            events = events.filter(timestamp__gt=since)
        if not count_default:
            # contains, not a key lookup: older events have no is_default key,
            # and excluding on a missing key would drop them too.
            events = events.exclude(payload__contains={"is_default": True})
        return events.count()

    @classmethod
    def anonymize_for_user(cls, user: "User") -> int:
        """SET_NULL on user FK for all events belonging to user.

        Returns the number of events anonymized.
        """
        return ActivityEvent.objects.filter(user=user).update(user=None)

    @classmethod
    def get_for_user_export(cls, user: "User") -> QuerySet:
        """Get all events for a user (GDPR Art. 15 export)."""
        return (
            ActivityEvent.objects.filter(user=user)
            .select_related("problem", "course")
            .order_by("timestamp")
        )

    @classmethod
    def get_for_research_export(
        cls,
        course: "Course | None" = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        event_types: list[str] | None = None,
    ) -> QuerySet:
        """Get events for research export with optional filters.

        Limited to users whose latest RESEARCH_USE consent is a grant (never
        demo accounts). Events whose user was deleted (user NULL) carry no
        verifiable consent and are left out.
        """
        from purplex.users_app.repositories.consent_repository import (
            ConsentRepository,
        )

        queryset = ActivityEvent.objects.filter(
            user_id__in=ConsentRepository.research_exportable_user_ids()
        ).select_related("user", "problem", "course")

        if course:
            queryset = queryset.filter(course=course)
        if start_date:
            queryset = queryset.filter(timestamp__gte=start_date)
        if end_date:
            queryset = queryset.filter(timestamp__lte=end_date)
        if event_types:
            queryset = queryset.filter(event_type__in=event_types)

        return queryset.order_by("timestamp")

    @classmethod
    def _probes_for_course(
        cls, course: "Course", user_ids: list[int], until: datetime
    ) -> QuerySet:
        """Probes of ``course``, and old ones that do not say which course.

        Probes of a deleted problem are left out: nothing says what was asked.
        """
        return ActivityEvent.objects.filter(
            Q(course=course)
            | Q(course__isnull=True, schema_version__lt=PROBE_COURSE_SCHEMA_VERSION),
            event_type="probe.execute",
            user_id__in=user_ids,
            problem__isnull=False,
            timestamp__lte=until,
        )

    @classmethod
    def count_probes_for_course(
        cls, course: "Course", user_ids: list[int], until: datetime
    ) -> list[dict[str, Any]]:
        """Count the probes ``iter_probes_for_course`` yields, in groups.

        Each group has ``user_id``, ``problem_id``, ``course_id``,
        ``claimed_course`` (the course id text in the payload, or None) and
        ``probes`` (how many).
        """
        return list(
            cls._probes_for_course(course, user_ids, until)
            .annotate(claimed_course=KT("payload__course_id"))
            .order_by()
            .values("user_id", "problem_id", "course_id", "claimed_course")
            .annotate(probes=Count("id"))
        )

    @classmethod
    def iter_probes_for_course(
        cls, course: "Course", user_ids: list[int], until: datetime
    ) -> Iterator[dict[str, Any]]:
        """Stream probes in time order, with the keys the groups above have."""
        return (
            cls._probes_for_course(course, user_ids, until)
            .annotate(claimed_course=KT("payload__course_id"))
            .order_by("timestamp", "id")
            .values(
                "id",
                "user_id",
                "problem_id",
                "course_id",
                "claimed_course",
                "timestamp",
                "payload",
                "schema_version",
            )
            .iterator(chunk_size=1000)
        )
