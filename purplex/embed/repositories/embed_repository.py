"""Data access for embeds."""

from django.db import transaction

from purplex.embed.models import Embed, EmbedMode
from purplex.problems_app.models import ProblemSetMembership


class EmbedRepository:
    """All ORM access to ``Embed``."""

    @staticmethod
    def get_active_by_public_id(public_id: str) -> Embed | None:
        """The active embed with this id, with its problem loaded, or None."""
        return (
            Embed.objects.select_related(
                "problem", "problem_set", "pl_integration", "lti_registration"
            )
            .filter(public_id=public_id, active=True)
            .first()
        )

    @staticmethod
    def get_or_create_lti_embed(
        *, problem, problem_set, registration, created_by
    ) -> tuple[Embed, bool] | None:
        """The LTI embed of a problem in a set for a registration, and whether
        it was created now; None when the set does not contain the problem.

        Nothing keeps an administrator from adding a second one, so there may
        be several: the oldest active one, else the oldest. Two requests at
        once create one embed, because the first holds the membership's row.

        Raises:
            ValidationError: ``Embed.clean`` refuses the new embed.
        """
        with transaction.atomic():
            in_set = ProblemSetMembership.objects.select_for_update().filter(
                problem_set=problem_set, problem=problem
            )
            if in_set.first() is None:
                return None
            key = {
                "mode": EmbedMode.LTI,
                "problem": problem,
                "problem_set": problem_set,
                "lti_registration": registration,
            }
            embed = Embed.objects.filter(**key).order_by("-active", "id").first()
            if embed is not None:
                return embed, False
            embed = Embed(**key, created_by=created_by)
            embed.full_clean()
            embed.save()
            return embed, True
