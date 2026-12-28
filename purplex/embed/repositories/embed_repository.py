"""Data access for embeds."""

from purplex.embed.models import Embed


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
