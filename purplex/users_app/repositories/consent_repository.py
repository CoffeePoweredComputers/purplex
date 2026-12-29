"""
Repository for consent queries that span many users.

Consent is an append-only trail (UserConsent): a withdrawal is a newer record
with granted=False, and a re-grant is a newer record again. A user's current
consent for a type is therefore their latest record of that type, the rule
ConsentService.has_active_consent applies to one user. The queries here apply
the same rule to every user at once, as subqueries, so exports can filter on
them without a per-user loop.
"""

from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.db.models import Q, QuerySet

from purplex.users_app.models import AccountKind, ConsentType, UserConsent

if TYPE_CHECKING:
    from purplex.problems_app.models import Course


class ConsentRepository:
    """Set-based reads of the UserConsent trail."""

    @classmethod
    def user_ids_with_active_consent(cls, consent_type: str) -> QuerySet:
        """User ids whose latest record of ``consent_type`` is an active grant.

        Returns a lazy ``values("user_id")`` queryset, meant to be used as a
        subquery (``user_id__in=...``). Records orphaned by account deletion
        (user NULL) never match. Ties on ``granted_at`` go to the newer row.
        """
        latest_per_user = (
            UserConsent.objects.filter(consent_type=consent_type, user__isnull=False)
            .order_by("user_id", "-granted_at", "-id")
            .distinct("user_id")
            .values("id")
        )
        return UserConsent.objects.filter(
            id__in=latest_per_user, granted=True, withdrawn_at__isnull=True
        ).values("user_id")

    @classmethod
    def research_exportable_user_ids(cls) -> QuerySet:
        """User ids whose data may appear in a research export.

        A user qualifies when their latest RESEARCH_USE record is a grant and
        their account is not an anonymous demo account (demo accounts are never
        exported, whatever their consent rows say).
        """
        return cls.user_ids_with_active_consent(ConsentType.RESEARCH_USE).exclude(
            user__profile__account_kind=AccountKind.DEMO
        )

    @classmethod
    def get_probe_export_students(cls, course: "Course") -> list[User]:
        """Who may appear in the probe research export of ``course``.

        Users with something in the course (an enrollment, a submission or an
        activity event) whose latest BEHAVIORAL_TRACKING record is a grant and
        who qualify for research exports at all (``research_exportable_user_ids``).
        """
        in_course = (
            Q(id__in=course.enrollments.values("user_id"))
            | Q(id__in=course.submissions.values("user_id"))
            | Q(id__in=course.activity_events.values("user_id"))
        )
        return list(
            User.objects.filter(
                in_course,
                id__in=cls.user_ids_with_active_consent(
                    ConsentType.BEHAVIORAL_TRACKING
                ),
            )
            .filter(id__in=cls.research_exportable_user_ids())
            .order_by("id")
        )
