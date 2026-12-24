"""Service for managing hint display and presentation logic."""

import logging
from typing import Any

logger = logging.getLogger(__name__)


class HintDisplayService:
    """
    Handle all hint display and presentation business logic.

    This service centralizes all hint display transformations and
    presentation logic that was previously scattered across views.
    """

    # Display name mappings for hint types
    HINT_TYPE_DISPLAY_NAMES = {
        "variable_fade": "Variable Fade",
        "subgoal_highlight": "Subgoal Highlighting",
        "suggested_trace": "Suggested Trace",
        "counterexample": "Counterexample",
    }

    # Emoji mappings for hint types
    HINT_TYPE_EMOJIS = {
        "variable_fade": "🏷️",
        "subgoal_highlight": "🎯",
        "suggested_trace": "🔍",
        "counterexample": "💡",
    }

    # Descriptions for hint types
    HINT_TYPE_DESCRIPTIONS = {
        "variable_fade": "Gradually reveals variable names in the solution",
        "subgoal_highlight": "Highlights key subgoals to solve the problem",
        "suggested_trace": "Provides a step-by-step trace through the solution",
        "counterexample": "Suggests an input to try against the claim",
    }

    @classmethod
    def get_display_name(cls, hint_type: str) -> str:
        """
        Get the display name for a hint type.

        Args:
            hint_type: The internal hint type identifier

        Returns:
            Human-readable display name
        """
        return cls.HINT_TYPE_DISPLAY_NAMES.get(
            hint_type, hint_type.replace("_", " ").title()
        )

    @classmethod
    def get_description(cls, hint_type: str) -> str:
        """
        Get the description for a hint type.

        Args:
            hint_type: The internal hint type identifier

        Returns:
            Description of what the hint type does
        """
        return cls.HINT_TYPE_DESCRIPTIONS.get(hint_type, "Provides helpful guidance")

    @classmethod
    def format_available_hints(
        cls, hints: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """
        Format available hints for API response.

        Args:
            hints: List of hint availability data

        Returns:
            Formatted list of hints for display
        """
        available_hints = []
        for hint in hints:
            title = cls.get_display_name(hint["type"])
            description = cls.get_description(hint["type"])

            available_hints.append(
                {
                    "type": hint["type"],
                    "title": title,
                    "description": description,
                    "unlocked": hint["available"],
                    "available": hint["available"],
                    "attempts_needed": hint["attempts_needed"],
                }
            )
        return available_hints

    @classmethod
    def get_hint_types_list(cls) -> list[dict[str, str]]:
        """
        Get a list of all hint types with their properties.

        Returns:
            List of dictionaries containing hint type information
        """
        return [
            {
                "type": hint_type,
                "display_name": display_name,
                "emoji": cls.HINT_TYPE_EMOJIS.get(hint_type, "💡"),
                "description": cls.HINT_TYPE_DESCRIPTIONS.get(hint_type, ""),
            }
            for hint_type, display_name in cls.HINT_TYPE_DISPLAY_NAMES.items()
        ]

    @classmethod
    def validate_hint_type(cls, hint_type: str) -> bool:
        """
        Validate if a hint type is recognized.

        Args:
            hint_type: The hint type to validate

        Returns:
            True if valid, False otherwise
        """
        return hint_type in cls.HINT_TYPE_DISPLAY_NAMES
